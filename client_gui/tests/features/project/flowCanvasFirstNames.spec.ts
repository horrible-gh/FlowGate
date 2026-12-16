import { beforeEach, describe, expect, it, vi } from 'vitest'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { CANVAS_CARD_STEP_COALESCE_MS, subscribeFlowCanvasChanges } from '@/features/project/flowCanvasEvents'

const refresh = (groupId: string, payload: Record<string, unknown>) => ({
  event_type: 'group_view_refresh', payload: { group_id: groupId, ...payload }, project: 'flowgate', group_id: groupId, doc_id: null,
})

describe('Canvas read on AI first names', () => {
  beforeEach(() => {
    sessionStorage.setItem('fg_access_token', 'jwt-1')
  })

  it('reads the named Flow again once per burst, with or without targets', async () => {
    const clock = fakeClock()
    const streams = eventSourceFake()
    const changed = vi.fn()
    const stop = subscribeFlowCanvasChanges('flowgate', { changed, resync: () => {} })
    const es = streams.connections[0]
    es.open()
    es.emit(refresh('f.0080', { reason: 'first_names', targets: ['flow', 'card'] }), { event: 'group_view_refresh' })
    es.emit(refresh('f.0080', { reason: 'first_names', targets: ['chat'], doc_id: 'f.0080.0002-CH' }), { event: 'group_view_refresh' })
    es.emit(refresh('f.0081', { reason: 'first_names' }), { event: 'group_view_refresh' })
    expect(changed).not.toHaveBeenCalled()
    await clock.advance(CANVAS_CARD_STEP_COALESCE_MS)
    await settle()
    expect(changed.mock.calls.map((call) => call[0]).sort()).toEqual(['f.0080', 'f.0081'])
    stop()
  })

  it('ignores group_view_refresh of other reasons', async () => {
    const clock = fakeClock()
    const streams = eventSourceFake()
    const changed = vi.fn()
    const stop = subscribeFlowCanvasChanges('flowgate', { changed, resync: () => {} })
    const es = streams.connections[0]
    es.open()
    es.emit(refresh('f.0080', { reason: 'module_deleted' }), { event: 'group_view_refresh' })
    es.emit(refresh('f.0080', {}), { event: 'group_view_refresh' })
    await clock.advance(CANVAS_CARD_STEP_COALESCE_MS * 2)
    await settle()
    expect(changed).not.toHaveBeenCalled()
    stop()
  })
})
