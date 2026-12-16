import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import * as ops from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { announceAuthSessionEnded } from '@shared/authSessionSignal'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer, flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import {
  DELETE_ROUTE, archiveWatchFake, deleteIds, deleteLog, endSession, flowA, flowAOfProjectQ, startSession,
} from '@testkit/seed/features/flowAttachments/operationsFixtures'
import { deferred } from '@testkit/time/deferred'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let clock: FakeClock

beforeEach(() => {
  startSession()
  clock = fakeClock()
})
afterEach(endSession)

const afterUndoTime = async () => {
  await clock.advance(UNDO_MS)
  await settle()
}

function startWatching() {
  const fake = archiveWatchFake()
  ops.startFlowAttachmentOperations({ subscribe: fake.subscribe, readArchived: fake.readArchived })
  return fake
}

describe('archive watch for the manager lifetime', () => {
  it('watches a Project only while it has pending or in-flight work', async () => {
    attachmentServer()
    const fake = startWatching()
    expect(ops.watchedProjects()).toEqual([])
    ops.stageDelete(flowA, [flowFile('a')])
    ops.stageDelete(flowAOfProjectQ, [flowFile('x')])
    await settle()
    expect(ops.watchedProjects().sort()).toEqual(['p', 'q'])
    expect(fake.subscribe).toHaveBeenCalledWith('p', expect.objectContaining({ events: ['group_view_refresh'] }))
    ops.undoItem(flowAOfProjectQ, 'x')
    await settle()
    expect(ops.watchedProjects()).toEqual(['p'])
    expect(fake.unsubscribed).toEqual(['q'])
    const slow = apiFake.hold()
    apiFake.on(DELETE_ROUTE, slow.reply, apiFake.ok({}))
    await afterUndoTime()
    // The group left the queue and is being sent: the leave-then-send step does not drop the watch.
    expect(fake.subscribe).toHaveBeenCalledTimes(2)
    expect(ops.watchedProjects()).toEqual(['p'])
    slow.release(apiFake.ok({}))
    await settle()
    expect(ops.watchedProjects()).toEqual([])
    expect(fake.listening('p')).toBe(0)
  })

  it('drops the unsent delete when an archive event for the Project arrives after the Designer was left', async () => {
    attachmentServer()
    const fake = startWatching()
    const disconnect = ops.connectReadOnly(() => null)
    ops.attachView(flowA, 'w1')
    ops.stageDelete(flowA, [flowFile('a')])
    ops.detachView(flowA, 'w1')
    disconnect()
    await settle()
    await clock.advance(2000)
    fake.readArchived.mockResolvedValueOnce(true)
    fake.fire('p')
    await settle()
    expect(fake.readArchived).toHaveBeenCalledWith('A')
    expect(ops.getFlowState(flowA).readOnly).toBe(true)
    expect(ops.pendingGroup(flowA, 'a')).toBeUndefined()
    await afterUndoTime()
    expect(deleteLog()).toEqual([])
  })

  it('keeps watching the first Project after the person moved to another one, and its archive drops only its own delete', async () => {
    attachmentServer()
    const fake = startWatching()
    const disconnect = ops.connectReadOnly((projectId) => (projectId === 'q' ? false : null))
    ops.stageDelete(flowA, [flowFile('a')])
    ops.stageDelete(flowAOfProjectQ, [flowFile('x')])
    await settle()
    fake.readArchived.mockImplementation(async (flowId) => flowId === 'A')
    fake.fire('p')
    await settle()
    await afterUndoTime()
    expect(deleteIds()).toEqual(['A:x'])
    expect(ops.getFlowState(flowA).readOnly).toBe(true)
    expect(ops.getFlowState(flowAOfProjectQ).readOnly).toBe(false)
    disconnect()
  })

  it('reads the archive state again after a stream resync because an event may have been missed', async () => {
    attachmentServer()
    const fake = startWatching()
    ops.stageDelete(flowA, [flowFile('a')])
    await settle()
    fake.readArchived.mockResolvedValueOnce(true)
    fake.resync('p')
    await settle()
    await afterUndoTime()
    expect(deleteLog()).toEqual([])
  })

  it('makes a group wait for an archive read still running when the undo time ends, and sends nothing if the Flow is archived', async () => {
    attachmentServer()
    const fake = startWatching()
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    await settle()
    await clock.advance(UNDO_MS - 100)
    const read = deferred<boolean>()
    fake.readArchived.mockImplementationOnce(() => read.promise)
    fake.fire('p')
    await clock.advance(100)
    await settle()
    expect(deleteLog()).toEqual([])
    read.resolve(true)
    await settle()
    await afterUndoTime()
    expect(deleteLog()).toEqual([])
    expect(ops.getFlowState(flowA).deleting.size).toBe(0)
    expect(ops.getFlowState(flowA).readOnly).toBe(true)
  })

  it('does not send the rest of a group that was archived and restored before the first answer', async () => {
    attachmentServer([flowFile('a'), flowFile('b')])
    const fake = startWatching()
    await ops.refresh(flowA)
    const first = apiFake.hold()
    apiFake.on(DELETE_ROUTE, first.reply, apiFake.ok({}))
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    await afterUndoTime()
    expect(deleteLog()).toHaveLength(1)
    fake.readArchived.mockResolvedValueOnce(true)
    fake.fire('p')
    await settle()
    expect(ops.getFlowState(flowA).readOnly).toBe(true)
    fake.readArchived.mockResolvedValueOnce(false)
    fake.fire('p')
    await settle()
    expect(ops.getFlowState(flowA).readOnly).toBe(false)
    first.release(apiFake.ok({}))
    await clock.advance(0)
    await settle()
    expect(deleteLog()).toHaveLength(1)
    expect(ops.getFlowState(flowA).files.map((file) => file.key)).toEqual(['b'])
  })

  it('changes nothing when the archive read fails, so the delete goes out when the undo time ends', async () => {
    attachmentServer()
    const fake = startWatching()
    ops.stageDelete(flowA, [flowFile('a')])
    await settle()
    fake.readArchived.mockRejectedValueOnce(new Error('offline'))
    fake.fire('p')
    await settle()
    await afterUndoTime()
    expect(deleteLog()).toHaveLength(1)
    expect(ops.getFlowState(flowA).readOnly).toBe(false)
  })

  it('stops every archive watch when the session ends and ignores a late archive answer of the old session', async () => {
    attachmentServer()
    const fake = startWatching()
    ops.stageDelete(flowA, [flowFile('a')])
    await settle()
    const read = deferred<boolean>()
    fake.readArchived.mockImplementationOnce(() => read.promise)
    fake.fire('p')
    announceAuthSessionEnded()
    expect(ops.watchedProjects()).toEqual([])
    expect(fake.listening('p')).toBe(0)
    read.resolve(true)
    await settle()
    expect(ops.getFlowState(flowA).readOnly).toBe(false)
  })
})
