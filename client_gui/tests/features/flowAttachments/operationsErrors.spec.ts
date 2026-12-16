import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import * as ops from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { apiFake } from '@testkit/network/apiFake'
import { conflict } from '@testkit/network/httpErrors'
import { attachmentServer, flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import {
  DELETE_ROUTE, UPLOAD_ROUTE, endSession, flowA, incoming, nameConflict, refusal, serverReason, startSession, uploadLog,
} from '@testkit/seed/features/flowAttachments/operationsFixtures'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const LIST_ROUTE = 'GET /api/v1/flows/:flow/attachments'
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

describe('a failure while the window is closed', () => {
  it('keeps a closed delete failure with the Flow, puts the file back in the list and marks the list for reading', async () => {
    const server = attachmentServer([flowFile('a'), flowFile('b')])
    await ops.refresh(flowA)
    const state = ops.getFlowState(flowA)
    const readsBefore = server.list.requests.length
    apiFake.on(DELETE_ROUTE, refusal('Locked.'))
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    expect(state.errors).toMatchObject([{ kind: 'delete', targets: ['a.txt'], text: 'Locked.' }])
    expect(state.errors[0]).toEqual(expect.objectContaining({ id: expect.any(Number), operation: expect.any(Number), order: expect.any(Number) }))
    expect(state.deleting.size).toBe(0)
    expect(state.files.map((file) => file.key)).toEqual(['a', 'b'])
    expect(state.dirty).toBe(true)
    expect(server.list.requests).toHaveLength(readsBefore)
  })

  it('brings back a file that a list read had dropped, from the snapshot taken when the delete was pressed', async () => {
    attachmentServer([flowFile('b')])
    await ops.refresh(flowA)
    apiFake.on(DELETE_ROUTE, refusal('Locked.'))
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    expect(ops.getFlowState(flowA).files.map((file) => file.key).sort()).toEqual(['a', 'b'])
  })

  it('keeps the failure through closing, reopening and a list read that succeeds because they clear nothing', async () => {
    attachmentServer([flowFile('a'), flowFile('b'), flowFile('c')])
    apiFake.on(DELETE_ROUTE, refusal('Locked.'))
    ops.attachView(flowA, 'w1')
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    ops.detachView(flowA, 'w1')
    ops.attachView(flowA, 'w2')
    await ops.refresh(flowA)
    await ops.refresh(flowA)
    ops.detachView(flowA, 'w2')
    ops.attachView(flowA, 'w3')
    expect(ops.getFlowState(flowA).errors).toHaveLength(1)
  })

  it('keeps the name of a failed closed upload and still uploads the remaining files', async () => {
    attachmentServer()
    apiFake.on(UPLOAD_ROUTE, refusal('Too big.'), apiFake.ok({}))
    ops.enqueueUpload(flowA, incoming(3))
    await settle()
    expect(uploadLog()).toHaveLength(3)
    expect(ops.getFlowState(flowA).errors).toMatchObject([{ kind: 'upload', targets: ['0.txt'], text: 'Too big.' }])
  })

  it('stores a failure without a server message as null so the reopened window writes its own generic text', async () => {
    attachmentServer()
    apiFake.on(DELETE_ROUTE, conflict())
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    expect(ops.getFlowState(flowA).errors[0]!.text).toBeNull()
  })

  it('shows files that failed for different reasons as separate lines and the same reason as one line with both names', async () => {
    attachmentServer()
    apiFake.on(DELETE_ROUTE, refusal('Locked.'), refusal('Locked.'), refusal('Gone.'))
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b'), flowFile('c')])
    await afterUndoTime()
    expect(ops.getFlowState(flowA).errors.map((error) => [error.targets, error.text])).toEqual([[['a.txt', 'b.txt'], 'Locked.'], [['c.txt'], 'Gone.']])
  })

  it('clears the note of files cancelled because the window closed with the close button path', async () => {
    attachmentServer()
    apiFake.on(UPLOAD_ROUTE, nameConflict('k', 'h'), apiFake.ok({}))
    ops.enqueueUpload(flowA, incoming(2))
    await settle()
    const state = ops.getFlowState(flowA)
    expect(state.cancelledUploads).toEqual(['0.txt'])
    expect(ops.clearCancelled(flowA)).toBe(true)
    expect(state.cancelledUploads).toEqual([])
    expect(ops.clearCancelled(flowA)).toBe(false)
  })
})

describe('a failed list read apart from a failed work', () => {
  it('does not replace a delete failure, and a successful read clears only itself', async () => {
    attachmentServer([flowFile('a')])
    ops.attachView(flowA, 'w')
    apiFake.on(DELETE_ROUTE, refusal('Locked.'))
    ops.stageDelete(flowA, [flowFile('a')])
    apiFake.on(LIST_ROUTE, refusal('Cannot read.'))
    await afterUndoTime()
    const state = ops.getFlowState(flowA)
    expect(state.errors).toMatchObject([{ kind: 'delete', text: 'Locked.' }])
    expect(state.readError).toMatchObject({ kind: 'read', text: 'Cannot read.' })
    apiFake.on(LIST_ROUTE, apiFake.ok({ attachments: [flowFile('a')] }))
    await ops.refresh(flowA)
    expect(state.readError).toBeNull()
    expect(state.errors).toHaveLength(1)
  })

  it('keeps a failed approval-request read of the window as the same read error, and the close button removes it', () => {
    ops.readFailed(flowA, serverReason('No approvals.'))
    const state = ops.getFlowState(flowA)
    expect(state.readError).toMatchObject({ kind: 'read', text: 'No approvals.' })
    expect(ops.clearError(flowA, state.readError!.id)).toBe(true)
    expect(state.readError).toBeNull()
  })
})

describe('the group decides and the list is read only after a failure', () => {
  it('does not make an old failure new by a later success, and reads no list when the group worked', async () => {
    const server = attachmentServer()
    ops.attachView(flowA, 'w')
    ops.actionFailed(flowA, 'download', serverReason('x'), ['x.txt'])
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    expect(server.list.requests).toHaveLength(0)
    expect(ops.getFlowState(flowA).errors).toEqual([])
  })

  it('reads the list once while a window shows it after a failed group', async () => {
    const server = attachmentServer()
    ops.attachView(flowA, 'w')
    apiFake.on(DELETE_ROUTE, refusal('Locked.'), refusal('Locked.'))
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    await afterUndoTime()
    expect(server.list.requests).toHaveLength(1)
  })

  it('judges the next group on its own so a failed delete does not hide it', async () => {
    const server = attachmentServer()
    ops.attachView(flowA, 'w')
    apiFake.on(DELETE_ROUTE, refusal('Locked.'), apiFake.ok({}))
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    const readsBefore = server.list.requests.length
    ops.stageDelete(flowA, [flowFile('b')])
    await afterUndoTime()
    expect(server.list.requests).toHaveLength(readsBefore)
  })
})
