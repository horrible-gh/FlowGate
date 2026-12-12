import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import * as ops from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { attachmentServer, flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import {
  DELETE_ROUTE, UPLOAD_ROUTE, deleteLog, deletedKey, endSession, flowA, incoming, nameConflict, refusal, serverReason, startSession, uploadLog,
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
const downloadFails = (text = 'x') => {
  ops.actionFailed(flowA, 'download', serverReason(text), ['x.txt'])
  return ops.getFlowState(flowA).errors.at(-1)!
}
const errorTexts = () => ops.getFlowState(flowA).errors.map((error) => error.text)

describe('when a failure goes away', () => {
  it('removes only the line of the close button and refuses an id that is not there', () => {
    const first = downloadFails('first')
    const second = downloadFails('second')
    ops.actionFailed(flowA, 'download', serverReason('other'), ['y.txt'])
    expect(ops.clearError(flowA, first.id)).toBe(true)
    expect(errorTexts()).toEqual(['second', 'other'])
    expect(ops.clearError(flowA, first.id)).toBe(false)
    expect(second.id).not.toBe(first.id)
  })

  it('clears a failure from before the press with the next successful delete', async () => {
    attachmentServer()
    downloadFails()
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    expect(ops.getFlowState(flowA).errors).toEqual([])
  })

  it('clears an older failure with the next successful upload batch', async () => {
    attachmentServer()
    downloadFails()
    ops.enqueueUpload(flowA, incoming(2))
    await settle()
    expect(ops.getFlowState(flowA).errors).toEqual([])
  })

  it('clears a failure from before the press with a successful download', () => {
    downloadFails()
    const started = ops.beginAction()
    ops.actionSucceeded(flowA, started)
    expect(ops.getFlowState(flowA).errors).toEqual([])
  })

  it('does not clear a failure that happened after the start of a success that finishes late', async () => {
    attachmentServer()
    const slow = apiFake.hold()
    apiFake.on(UPLOAD_ROUTE, slow.reply)
    ops.enqueueUpload(flowA, incoming(1))
    await settle()
    const state = ops.getFlowState(flowA)
    apiFake.on(DELETE_ROUTE, refusal('Locked.'))
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    expect(state.errors).toMatchObject([{ kind: 'delete' }])
    slow.release(apiFake.ok({}))
    await settle()
    expect(state.errors).toMatchObject([{ kind: 'delete', text: 'Locked.' }])
  })

  it('does not clear a failure with a delete pressed before it that succeeds after it', async () => {
    attachmentServer()
    ops.stageDelete(flowA, [flowFile('a')])
    await clock.advance(2000)
    downloadFails()
    await afterUndoTime()
    expect(deleteLog()).toHaveLength(1)
    expect(ops.getFlowState(flowA).errors).toHaveLength(1)
  })

  it('keeps its own failure and clears nothing when a group failed in part, even though the other part worked', async () => {
    attachmentServer()
    downloadFails()
    apiFake.on(DELETE_ROUTE, apiFake.ok({}), refusal('Locked.'))
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    await afterUndoTime()
    expect(errorTexts()).toEqual(['x', 'Locked.'])
  })

  it('clears the failure of an earlier group when a later group all worked', async () => {
    attachmentServer()
    apiFake.on(DELETE_ROUTE, refusal('Locked.'), apiFake.ok({}))
    ops.stageDelete(flowA, [flowFile('a')])
    await afterUndoTime()
    expect(ops.getFlowState(flowA).errors).toHaveLength(1)
    ops.stageDelete(flowA, [flowFile('b'), flowFile('c')])
    await afterUndoTime()
    expect(ops.getFlowState(flowA).errors).toEqual([])
  })

  it('keeps the failure of an upload batch that failed in part, and clears older ones with a batch that all worked', async () => {
    attachmentServer()
    apiFake.on(UPLOAD_ROUTE, apiFake.ok({}), refusal('Too big.'), apiFake.ok({}))
    ops.enqueueUpload(flowA, incoming(3))
    await settle()
    expect(ops.getFlowState(flowA).errors).toMatchObject([{ kind: 'upload', targets: ['1.txt'] }])
    ops.enqueueUpload(flowA, incoming(2))
    await settle()
    expect(ops.getFlowState(flowA).errors).toEqual([])
  })

  it('clears the cancelled-files note recorded before a later success but not the note of its own batch', async () => {
    attachmentServer()
    apiFake.on(UPLOAD_ROUTE, nameConflict('k', 'h'), apiFake.ok({}))
    ops.enqueueUpload(flowA, incoming(2))
    await settle()
    // Its own batch finished fine and kept the note.
    expect(ops.getFlowState(flowA).cancelledUploads).toEqual(['0.txt'])
    ops.enqueueUpload(flowA, incoming(1))
    await settle()
    expect(ops.getFlowState(flowA).cancelledUploads).toEqual([])
  })

  it('clears nothing when a read-only lock stops the work, because that is not a success', async () => {
    attachmentServer()
    downloadFails()
    ops.stageDelete(flowA, [flowFile('a')])
    ops.setReadOnly(flowA, true)
    await afterUndoTime()
    expect(deleteLog()).toEqual([])
    expect(ops.getFlowState(flowA).errors).toHaveLength(1)
  })

  it('never discards a kept failure by itself: every one of many failures stays and the same failure is not repeated', () => {
    for (let index = 0; index < 7; index += 1) ops.actionFailed(flowA, 'download', serverReason(`m${index}`), [`f${index}.txt`])
    ops.actionFailed(flowA, 'download', serverReason('m6'), ['f6.txt'])
    expect(errorTexts()).toEqual(['m0', 'm1', 'm2', 'm3', 'm4', 'm5', 'm6'])
  })

  it('keeps six upload failures of a closed window after closing and reopening, until the close button or a later success removes them', async () => {
    attachmentServer()
    apiFake.on(UPLOAD_ROUTE, (request: RecordedRequest) => refusal(`No ${(request.body as { file: File }).file.name}.`))
    ops.attachView(flowA, 'w1')
    ops.detachView(flowA, 'w1')
    ops.enqueueUpload(flowA, incoming(6))
    await settle()
    expect(uploadLog()).toHaveLength(6)
    const state = ops.getFlowState(flowA)
    const expected = ['0.txt', '1.txt', '2.txt', '3.txt', '4.txt', '5.txt']
    expect(state.errors.map((error) => error.targets[0]).sort()).toEqual(expected)
    ops.attachView(flowA, 'w2')
    await ops.refresh(flowA)
    ops.detachView(flowA, 'w2')
    ops.attachView(flowA, 'w3')
    // Reopening and reading the list clear nothing.
    expect(state.errors.map((error) => error.targets[0]).sort()).toEqual(expected)
    expect(ops.clearError(flowA, state.errors[0]!.id)).toBe(true)
    expect(state.errors).toHaveLength(5)
    apiFake.on(UPLOAD_ROUTE, apiFake.ok({}))
    ops.enqueueUpload(flowA, incoming(1))
    await settle()
    expect(state.errors).toEqual([])
  })

  it('keeps six delete failures of a closed window and puts every file back in the list', async () => {
    const six = ['a', 'b', 'c', 'd', 'e', 'f'].map((key) => flowFile(key))
    attachmentServer(six)
    await ops.refresh(flowA)
    apiFake.on(DELETE_ROUTE, (request: RecordedRequest) => refusal(`Locked ${deletedKey(request)}.`))
    ops.stageDelete(flowA, six)
    await afterUndoTime()
    const state = ops.getFlowState(flowA)
    expect(state.errors.map((error) => error.text).sort()).toEqual(six.map((file) => `Locked ${file.key}.`))
    expect(state.files.map((file) => file.key).sort()).toEqual(['a', 'b', 'c', 'd', 'e', 'f'])
  })
})
