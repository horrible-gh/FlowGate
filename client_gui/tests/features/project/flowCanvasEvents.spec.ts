import { beforeEach, describe, expect, it, vi } from 'vitest'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { CANVAS_CLIENT_ID } from '@/features/project/flowCanvasApi'
import { CANVAS_STREAM_RETRY_MS, changedFlowOf, subscribeFlowCanvasChanges } from '@/features/project/flowCanvasEvents'

const frame = (flowId: string, origin: string | null, type = 'graph_canvas_changed') => ({
  event_type: type,
  payload: { flow_id: flowId, reason: 'layout', actor_user_id: 'u_kim', origin_client_id: origin, node_keys: [] },
  project: 'flowgate',
  group_id: flowId,
  doc_id: null,
})

describe('Canvas change subscription', () => {
  beforeEach(() => {
    sessionStorage.setItem('fg_access_token', 'jwt-1')
  })

  it("opens the existing project stream and reports other tabs' changes per Flow, not its own", () => {
    const streams = eventSourceFake()
    const changed: string[] = []
    const resync = vi.fn()
    const stop = subscribeFlowCanvasChanges('flowgate', { changed: (f) => changed.push(f), resync })
    const es = streams.connections[0]
    const url = new URL(es.url)
    expect(url.pathname.endsWith('/api/v1/events/stream')).toBe(true)
    expect([url.searchParams.get('project'), url.searchParams.get('token')]).toEqual(['flowgate', 'jwt-1'])
    es.open()
    es.emit(frame('f.0051', 'tab_other'), { event: 'graph_canvas_changed' })
    es.emit(frame('f.0051', CANVAS_CLIENT_ID), { event: 'graph_canvas_changed' })
    es.emit(frame('f.0048', null), { event: 'graph_canvas_changed' })
    es.emit(frame('f.0049', 'tab_other', 'flow_ownership_changed'), { event: 'flow_ownership_changed' })
    expect(changed).toEqual(['f.0051', 'f.0048', 'f.0049'])
    expect(resync).not.toHaveBeenCalled()
    stop()
    expect(es.closed).toBe(true)
  })

  it('coalesces document changes from this tab so card buttons refresh without selection', async () => {
    const clock = fakeClock()
    const streams = eventSourceFake()
    const changed = vi.fn()
    const stop = subscribeFlowCanvasChanges('flowgate', { changed, resync: () => {} })
    const es = streams.connections[0]
    es.emit(frame('f.0051', CANVAS_CLIENT_ID, 'document_explorer_refresh'), { event: 'document_explorer_refresh' })
    es.emit(frame('f.0051', CANVAS_CLIENT_ID, 'document_explorer_refresh'), { event: 'document_explorer_refresh' })
    await clock.advance(1000)
    await settle()
    expect(changed).toHaveBeenCalledTimes(1)
    expect(changed).toHaveBeenCalledWith('f.0051')
    stop()
  })

  it('reads the Flow again once when a question on its document is asked or answered', async () => {
    const clock = fakeClock()
    const streams = eventSourceFake()
    const changed = vi.fn()
    const stop = subscribeFlowCanvasChanges('flowgate', { changed, resync: () => {} })
    const es = streams.connections[0]
    const question = (type: string, flowId: string | null) => ({
      event_type: type, payload: { doc_id: 'f.0051.0002-T' }, project: 'flowgate', group_id: flowId, doc_id: 'f.0051.0002-T',
    })
    es.emit(question('qna_q_registered', 'f.0051'), { event: 'qna_q_registered' })
    es.emit(question('qna_answer_registered', 'f.0051'), { event: 'qna_answer_registered' })
    es.emit(question('qna_q_registered', null), { event: 'qna_q_registered' })
    expect(changed).not.toHaveBeenCalled()
    await clock.advance(1000)
    await settle()
    expect(changed.mock.calls).toEqual([['f.0051']])
    es.emit(question('qna_answer_registered', 'f.0051'), { event: 'qna_answer_registered' })
    await clock.advance(1000)
    await settle()
    expect(changed.mock.calls).toEqual([['f.0051'], ['f.0051']])
    stop()
  })

  it('resyncs after a reconnect and opens a fresh stream (new token) after a closed one', async () => {
    const clock = fakeClock()
    const streams = eventSourceFake()
    const resync = vi.fn()
    const stop = subscribeFlowCanvasChanges('flowgate', { changed: () => {}, resync })
    const first = streams.connections[0]
    first.open()
    first.fail()
    await clock.advance(CANVAS_STREAM_RETRY_MS)
    await settle()
    const again = streams.connections[1]
    again.open()
    expect(resync).toHaveBeenCalledTimes(1)
    expect(streams.connections).toHaveLength(2)
    sessionStorage.setItem('fg_access_token', 'jwt-2')
    // A browser that gives up on a stream marks it CLOSED before it reports the error.
    again.readyState = again.CLOSED
    again.emit('', { event: 'error' })
    await clock.advance(CANVAS_STREAM_RETRY_MS)
    await settle()
    const second = streams.connections[2]
    expect(new URL(second.url).searchParams.get('token')).toBe('jwt-2')
    second.open()
    expect(resync).toHaveBeenCalledTimes(2)
    stop()
    expect(second.closed).toBe(true)
  })

  it('stops a pending reopen on unsubscribe, ignores unreadable frames and is a no-op without EventSource', async () => {
    // jsdom has no EventSource; the subscription is then a no-op. Checked before any fake is installed.
    expect(typeof EventSource).toBe('undefined')
    expect(() => subscribeFlowCanvasChanges('flowgate', { changed: () => {}, resync: () => {} })()).not.toThrow()
    const clock = fakeClock()
    const streams = eventSourceFake()
    const stop = subscribeFlowCanvasChanges('flowgate', { changed: () => {}, resync: () => {} })
    const first = streams.connections[0]
    first.readyState = first.CLOSED
    first.emit('', { event: 'error' })
    stop()
    await clock.advance(CANVAS_STREAM_RETRY_MS * 2)
    await settle()
    expect(streams.connections).toHaveLength(1)
    expect(changedFlowOf('not json')).toBeNull()
    expect(changedFlowOf(JSON.stringify({ payload: {} }))).toBeNull()
  })
})
