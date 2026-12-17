import { describe, expect, it } from 'vitest'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { fakeClock } from '@testkit/time/fakeClock'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { ARCHIVE_FLOW_ID as F, openArchivedCenter } from '@testkit/seed/features/designer/center/archivedFlowSource'

const WRITES = [
  'saveLayout', 'saveDraft', 'confirmDraft', 'validateDraft', 'startRun', 'pauseRun', 'resumeRun', 'stopRun', 'writeCardHold', 'timeMachine', 'saveNodeTitle',
] as const

describe('archived Flow viewing', () => {
  it.each(['pending', 'failed', 'archived'])('keeps a readable tab and blocks every center mutation while %s', async (state) => {
    const pending = deferred<{ archived: boolean }>()
    const { center, source } = await openArchivedCenter(() => state === 'pending' ? pending.promise : state === 'failed'
      ? Promise.reject(new Error('offline')) : Promise.resolve({ archived: true }))
    expect(center.activeGraphLoad.value?.status).toBe('ready')
    expect(center.state.tabs).toHaveLength(1)
    expect(center.runMarks(F).lock).toBe('archived')
    center.selectNode(F, 'a')
    const target = toInspectorTarget(center.activeSelection.value)!
    expect(target).toMatchObject({ readOnly: 'archived', settingsReadOnly: 'archived', canApprove: false, canEditTitle: false })
    const { graph } = center.activeGraphLoad.value as unknown as { graph: FlowGraph }
    expect(toVueFlowNodes(graph, ['a'], new Map(), { marks: center.runMarks(F), selectMode: true })
      .every((node) => !node.draggable && !node.connectable)).toBe(true)
    expect(center.removeNode(F, 'a')).toBe(false)
    expect(center.connectNodes(F, 'a', 'b')).toBe(false)
    expect(center.moveNodes(F, [{ nodeId: 'a', x: 100, y: 100 }])).toBe(false)
    expect(center.undoEdit(F)).toBe(false)
    expect(center.redoEdit(F)).toBe(false)
    expect(center.prepareRun(F)).toBe(false)
    expect(await center.runFlow(F, 'full')).toBe(false)
    expect(await center.pauseRun(F)).toBe(false)
    expect(await center.stopRun(F)).toBe(false)
    expect(await center.resumeRun(F)).toBe(false)
    expect(await center.setCardHold(F, 'a', true)).toBe(false)
    expect(center.askTimeMachine(F, 'a')).toBe(false)
    expect((await center.saveNodeTitle(F, 'a', 'Changed')).ok).toBe(false)
    await center.confirmDraft(F)
    await center.validateDraft(F)
    center.commitViewport(F, { x: 25, y: 35, zoom: 1.4 })
    expect(center.activeView.value?.viewport).toEqual({ x: 25, y: 35, zoom: 1.4 })
    center.closeFlow(F)
    await settle(6)
    for (const name of WRITES) expect(source[name], name).not.toHaveBeenCalled()
  })

  it('restores editing in the existing tab and keeps the active Flow behavior', async () => {
    const { center, source } = await openArchivedCenter(async () => ({ archived: true }))
    center.setFlowArchived(F, false)
    expect(center.isFlowReadOnly(F)).toBe(false)
    expect(center.removeNode(F, 'a')).toBe(true)
    center.closeFlow(F) // flush the legitimate draft save
    await settle(6)
    expect(source.saveDraft).toHaveBeenCalledTimes(1)
  })

  it('cancels the queued layout and draft writes when an archive event arrives, before close flushes them', async () => {
    const clock = fakeClock()
    const { center, source } = await openArchivedCenter(async () => ({ archived: false }))
    center.commitViewport(F, { x: 10, y: 20, zoom: 1.2 })
    expect(center.removeNode(F, 'a')).toBe(true)
    center.setFlowArchived(F, true)
    center.closeFlow(F)
    await clock.advance(100)
    await settle(6)
    expect(source.saveLayout).not.toHaveBeenCalled()
    expect(source.saveDraft).not.toHaveBeenCalled()
  })

  it.each([false, true])('flushes the active saves on a project switch and refuses archived saves (archived=%s)', async (archived) => {
    const clock = fakeClock()
    const { center, source } = await openArchivedCenter(async () => ({ archived: false }))
    expect(center.removeNode(F, 'a')).toBe(true)
    if (archived) center.setFlowArchived(F, true)
    center.setProject('another-project')
    await clock.advance(100)
    await settle(6)
    expect(source.saveDraft).toHaveBeenCalledTimes(archived ? 0 : 1)
  })

  it('keeps an old archive read from unlocking a newer archive event or another opening', async () => {
    const pending = deferred<{ archived: boolean }>()
    const { center } = await openArchivedCenter(() => pending.promise)
    center.setFlowArchived(F, true)
    pending.resolve({ archived: false })
    await settle(6)
    expect(center.isFlowReadOnly(F)).toBe(true)
    expect(center.state.tabs).toHaveLength(1)
  })

  it('shows the last answer while a Canvas re-read asks the archive again, and locks when that read fails', async () => {
    let read: () => Promise<{ archived: boolean }> = async () => ({ archived: false })
    const { center } = await openArchivedCenter(() => read())
    expect(center.isFlowReadOnly(F)).toBe(false)

    const pending = deferred<{ archived: boolean }>()
    read = () => pending.promise
    center.refreshFlow(F)
    await settle(6)
    expect(center.isFlowShownReadOnly(F)).toBe(false)
    expect(center.isFlowReadOnly(F)).toBe(true)
    pending.resolve({ archived: true })
    await settle(6)
    expect(center.isFlowReadOnly(F)).toBe(true)

    center.setFlowArchived(F, false)
    read = () => Promise.reject(new Error('offline'))
    center.refreshFlow(F)
    await settle(6)
    expect(center.isFlowArchived(F)).toBeNull()
    expect(center.isFlowReadOnly(F)).toBe(true)
    expect(center.isFlowShownReadOnly(F)).toBe(true)
  })
})
