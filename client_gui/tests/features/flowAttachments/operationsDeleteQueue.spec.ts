import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { nextTick, ref } from 'vue'
import * as ops from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer, flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import {
  DELETE_ROUTE, deleteIds, deleteLog, endSession, flowA, flowAOfProjectQ, flowB, refusal, startSession,
} from '@testkit/seed/features/flowAttachments/operationsFixtures'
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

describe('delete timing', () => {
  it('sends a staged delete once, exactly when the undo time ends, with no window attached', async () => {
    attachmentServer([flowFile('a'), flowFile('b')])
    const view = ops.attachView(flowA, 'w1')
    await ops.refresh(flowA)
    ops.stageDelete(flowA, [view.files[0]!])
    ops.detachView(flowA, 'w1')
    await clock.advance(UNDO_MS - 1)
    await settle()
    expect(deleteLog()).toEqual([])
    await clock.advance(1)
    await settle()
    expect(deleteLog()).toEqual([{ flow: 'A', key: 'a', sha: 'sha-a' }])
    await clock.advance(10000)
    await settle()
    expect(deleteLog()).toHaveLength(1)
    expect(ops.getFlowState(flowA).files.map((file) => file.key)).toEqual(['b'])
    expect(ops.getFlowState(flowA).deleting.size).toBe(0)
  })

  it('keeps the pending group, its start and the time left when a window is attached again, and an undo then sends nothing', async () => {
    attachmentServer()
    ops.attachView(flowA, 'w1')
    ops.stageDelete(flowA, [flowFile('a')])
    const start = ops.pendingGroup(flowA, 'a')!.start
    ops.detachView(flowA, 'w1')
    await clock.advance(3000)
    await settle()
    const state = ops.attachView(flowA, 'w2')
    expect(state).toBe(ops.getFlowState(flowA))
    expect(ops.pendingGroup(flowA, 'a')?.start).toBe(start)
    expect(clock.now() - start).toBe(3000)
    ops.undoItem(flowA, 'a')
    await afterUndoTime()
    expect(deleteLog()).toEqual([])
  })

  it('sends the snapshot taken when the delete was pressed even if a later list read changed or dropped the file', async () => {
    const server = attachmentServer()
    ops.stageDelete(flowA, [flowFile('a', { content_sha256: 'old-hash' })])
    server.files = [flowFile('b')]
    await ops.refresh(flowA)
    expect(ops.pendingFiles(flowA).map((file) => file.key)).toEqual(['a'])
    await afterUndoTime()
    expect(deleteLog()).toEqual([{ flow: 'A', key: 'a', sha: 'old-hash' }])
  })

  it('keeps the file, records the server reason and reads the list again when a delete fails while a window shows the Flow', async () => {
    const server = attachmentServer([flowFile('a'), flowFile('b')])
    ops.attachView(flowA, 'w')
    await ops.refresh(flowA)
    apiFake.on(DELETE_ROUTE, refusal('The file changed.'))
    ops.stageDelete(flowA, [flowFile('a')])
    const readsBefore = server.list.requests.length
    await afterUndoTime()
    const state = ops.getFlowState(flowA)
    expect(state.errors).toMatchObject([{ kind: 'delete', targets: ['a.txt'], text: 'The file changed.' }])
    expect(state.deleting.size).toBe(0)
    expect(state.files.map((file) => file.key)).toEqual(['a', 'b'])
    expect(server.list.requests).toHaveLength(readsBefore + 1)
  })

  it('keeps the meaning of the row undo, the numbered undo of the latest group of several files and the undo of the latest group', async () => {
    attachmentServer()
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    ops.stageDelete(flowA, [flowFile('c')])
    ops.stageDelete(flowA, [flowFile('c')])
    expect(ops.bulkGroup(flowA)?.items.map((item) => item.key)).toEqual(['a', 'b'])
    expect(ops.undoLast(flowA)).toBe(true)
    expect(ops.pendingGroup(flowA, 'c')).toBeUndefined()
    ops.undoItem(flowA, 'a')
    expect(ops.pendingGroup(flowA, 'b')?.items.map((item) => item.key)).toEqual(['b'])
    expect(ops.undoGroup(flowA, ops.pendingGroup(flowA, 'b'))).toBe(true)
    expect(ops.undoLast(flowA)).toBe(false)
    await afterUndoTime()
    expect(deleteLog()).toEqual([])
  })
})

describe('delete scopes', () => {
  it('keeps Flows and Projects apart so the undo of one Flow never takes back another Flow', async () => {
    attachmentServer()
    ops.stageDelete(flowA, [flowFile('a')])
    ops.stageDelete(flowB, [flowFile('b')])
    ops.stageDelete(flowAOfProjectQ, [flowFile('x')])
    expect(ops.undoLast(flowB)).toBe(true)
    expect(ops.pendingGroup(flowA, 'a')).toBeDefined()
    expect(ops.pendingGroup(flowAOfProjectQ, 'x')).toBeDefined()
    expect(ops.getFlowState(flowA)).not.toBe(ops.getFlowState(flowAOfProjectQ))
    await afterUndoTime()
    expect(deleteIds().sort()).toEqual(['A:a', 'A:x'])
  })

  it('answers false and creates no state when undo is asked for a Flow that has none', () => {
    const none = { projectId: 'p', flowId: 'none' }
    expect(ops.undoLast(none)).toBe(false)
    expect(ops.hasView(none)).toBe(false)
  })
})

describe('delete and read-only', () => {
  it('drops the unsent deletes when the Flow turns read-only, does not bring them back, and sends new deletes again', async () => {
    attachmentServer()
    ops.stageDelete(flowA, [flowFile('a')])
    ops.setReadOnly(flowA, true)
    expect(ops.pendingGroup(flowA, 'a')).toBeUndefined()
    ops.setReadOnly(flowA, false)
    await afterUndoTime()
    expect(deleteLog()).toEqual([])
    ops.stageDelete(flowA, [flowFile('b')])
    await afterUndoTime()
    expect(deleteLog()).toHaveLength(1)
  })

  it('keeps the files not sent yet when the Flow turns read-only while a group is being sent', async () => {
    attachmentServer([flowFile('a'), flowFile('b')])
    await ops.refresh(flowA)
    const first = apiFake.hold()
    apiFake.on(DELETE_ROUTE, first.reply, apiFake.ok({}))
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    await afterUndoTime()
    expect(deleteLog()).toHaveLength(1)
    expect([...ops.getFlowState(flowA).deleting]).toEqual(['a', 'b'])
    ops.setReadOnly(flowA, true)
    first.release(apiFake.ok({}))
    await clock.advance(0)
    await settle()
    expect(deleteLog()).toHaveLength(1)
    expect(ops.getFlowState(flowA).deleting.size).toBe(0)
    expect(ops.getFlowState(flowA).files.map((file) => file.key)).toEqual(['b'])
  })

  it('still does not send the rest of a group when the Flow is read-only and then writable again before the first answer', async () => {
    attachmentServer([flowFile('a'), flowFile('b')])
    await ops.refresh(flowA)
    const first = apiFake.hold()
    apiFake.on(DELETE_ROUTE, first.reply, apiFake.ok({}))
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    await afterUndoTime()
    expect(deleteLog()).toHaveLength(1)
    ops.setReadOnly(flowA, true)
    ops.setReadOnly(flowA, false)
    expect(ops.getFlowState(flowA).readOnly).toBe(false)
    first.release(apiFake.ok({}))
    await clock.advance(0)
    await settle()
    await clock.advance(10000)
    await settle()
    expect(deleteLog()).toEqual([{ flow: 'A', key: 'a', sha: 'sha-a' }])
    expect(ops.getFlowState(flowA).deleting.size).toBe(0)
    expect(ops.getFlowState(flowA).files.map((file) => file.key)).toEqual(['b'])
    ops.stageDelete(flowA, [flowFile('b')])
    await afterUndoTime()
    expect(deleteLog()).toHaveLength(2)
    expect(deleteLog().at(-1)).toMatchObject({ flow: 'A', key: 'b' })
  })

  it('follows the archive state from outside the windows: true drops, null changes nothing, false unlocks', async () => {
    attachmentServer()
    const archived = ref<Record<string, boolean | null>>({ A: null, B: false })
    const disconnect = ops.connectReadOnly((projectId, flowId) => (projectId === 'p' ? archived.value[flowId] ?? null : null))
    ops.stageDelete(flowA, [flowFile('a')])
    ops.stageDelete(flowB, [flowFile('b')])
    await nextTick()
    expect(ops.pendingGroup(flowA, 'a')).toBeDefined()
    archived.value = { A: true, B: false }
    await nextTick()
    expect(ops.pendingGroup(flowA, 'a')).toBeUndefined()
    expect(ops.getFlowState(flowA).readOnly).toBe(true)
    archived.value = { A: false, B: false }
    await nextTick()
    expect(ops.getFlowState(flowA).readOnly).toBe(false)
    disconnect()
    archived.value = { A: true, B: true }
    await nextTick()
    expect(ops.pendingGroup(flowB, 'b')).toBeDefined()
    await afterUndoTime()
    expect(deleteLog().map((entry) => entry.flow)).toEqual(['B'])
  })
})
