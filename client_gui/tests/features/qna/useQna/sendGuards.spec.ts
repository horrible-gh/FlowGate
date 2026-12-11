import { beforeEach, describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { serverError } from '@testkit/network/httpErrors'
import { qnaProbeMount } from '@testkit/seed/features/qna/qnaProbe'
import { qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'

const SUPERSEDING_DOC = 'flowgate.v02.0048.0015-TR'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

// Sending waits for the document read: not only the window's form, the send functions themselves.
describe('sending while the document is not known to be current', () => {
  it.each([
    ['the document read not back', () => server.holdNext('document'), 'reason.body_unconfirmed'],
    ['the document read failed', () => server.failReads('document', serverError()), 'reason.body_unconfirmed'],
    [
      'the AI activity read failed and the document read says superseded',
      () => {
        server.failReads('activity', serverError())
        server.supersededBy = SUPERSEDING_DOC
      },
      'reason.history',
    ],
  ] as const)('sends nothing when %s, and keeps reading and asking', async (_label, arrange, reason) => {
    const release = arrange()
    const { state } = await qnaProbeMount(qnaTarget())
    expect(state.items?.map((item) => item.id)).toEqual([10, 13, 12, 11])
    expect(state.availability.answer).toEqual({ visible: false, enabled: false, reason })
    expect(state.availability.ai_request).toEqual({ visible: false, enabled: false, reason })
    expect(state.availability.ask.enabled).toBe(true)
    expect(await state.answer(13, '완료 기준', [])).toBe(false)
    expect(await state.answer(10, '', ['o1'])).toBe(false)
    expect(await state.requestAi(13, null)).toBe(false)
    expect(server.writes()).toEqual([])
    if (typeof release === 'function') {
      release()
      await settle(3)
    }
  })

  it('sends once the document is current, and closes answering again after a failed document read until one is back', async () => {
    const { state } = await qnaProbeMount(qnaTarget())
    expect(state.availability.answer.enabled).toBe(true)
    server.refuseNext('document', serverError())
    expect(await state.answer(13, '완료 기준', [])).toBe(true)
    expect(server.answers()).toHaveLength(1)
    expect(state.availability.answer).toEqual({ visible: false, enabled: false, reason: 'reason.body_unconfirmed' })
    expect(await state.answer(12, '필요합니다', [])).toBe(false)
    expect(server.answers()).toHaveLength(1)
    await state.reload()
    expect(state.availability.answer.enabled).toBe(true)
  })

  it('keeps a superseded document read when a later document read fails', async () => {
    server.supersededBy = SUPERSEDING_DOC
    const { state } = await qnaProbeMount(qnaTarget())
    expect(state.availability.answer.reason).toBe('reason.history')
    server.failReads('document', serverError())
    await state.reload()
    expect(state.availability.answer.reason).toBe('reason.history')
    expect(await state.answer(13, '완료 기준', [])).toBe(false)
    expect(server.writes()).toEqual([])
  })
})
