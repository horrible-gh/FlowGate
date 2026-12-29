/**
 * The project event hub: one EventSource per project shared by every subscriber (the Canvas adapter and any
 * other), closed with the last unsubscribe, reconnected after a drop (resync) or after a closed stream (a fresh
 * stream with the current token), and frames passed on as signals only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { CANVAS_CLIENT_ID } from '@/features/project/flowCanvasApi'
import { CANVAS_STREAM_RETRY_MS, subscribeFlowCanvasChanges } from '@/features/project/flowCanvasEvents'
import { PROJECT_STREAM_RETRY_MS, parseProjectEvent, subscribeProjectEvents, type ProjectEventSubscription } from '@/features/project/projectEvents'
import { useProjectStore } from '@/features/project/store'
import { consoleCapture } from '@testkit/browser/consoleCapture'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { giveUp, recordingSubscription, serverFrame } from '@testkit/seed/features/project/projectHubStreams'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let stream: ProjectEventFrames
let clock: FakeClock
// Every subscription a case makes is released after it, so a failing case leaves no hub behind.
const stops: Array<() => void> = []

function hub(projectId: string, subscription: ProjectEventSubscription) {
  const stop = subscribeProjectEvents(projectId, subscription)
  stops.push(stop)
  return stop
}

function canvas(projectId: string, handlers: Parameters<typeof subscribeFlowCanvasChanges>[1]) {
  const stop = subscribeFlowCanvasChanges(projectId, handlers)
  stops.push(stop)
  return stop
}

const live = () => stream.connections()

describe('project event hub', () => {
  beforeEach(() => {
    clock = fakeClock()
    stream = projectEventFrames()
    sessionStorage.setItem('fg_access_token', 'jwt-1')
  })
  afterEach(() => {
    for (const stop of stops.splice(0)) stop()
  })

  it('keeps the Canvas retry wait the hub uses', () => {
    expect(CANVAS_STREAM_RETRY_MS).toBe(PROJECT_STREAM_RETRY_MS)
  })

  it('two subscribers (Canvas + another) share one connection and each hears only its names', () => {
    const changed: string[] = []
    const stopCanvas = canvas('flowgate', { changed: (f) => changed.push(f), resync: () => {} })
    const other = recordingSubscription(['doc_review_status_changed'])
    const stopOther = hub('flowgate', other.subscription)

    expect(stream.events.connections).toHaveLength(1)
    const es = stream.events.connections[0]
    const url = new URL(es.url)
    expect(url.pathname.endsWith('/api/v1/events/stream')).toBe(true)
    expect([url.searchParams.get('project'), url.searchParams.get('token')]).toEqual(['flowgate', 'jwt-1'])
    // One listener per name on the shared connection, added when a subscriber asks for it.
    expect(['graph_canvas_changed', 'flow_ownership_changed', 'doc_review_status_changed'].map((t) => stream.listened(es, t))).toEqual([1, 1, 1])

    stream.open()
    stream.emit('graph_canvas_changed', { payload: { flow_id: 'f.0051', origin_client_id: 'tab_other' }, groupId: 'f.0051' })
    stream.emit('graph_canvas_changed', { payload: { flow_id: 'f.0051', origin_client_id: CANVAS_CLIENT_ID }, groupId: 'f.0051' })
    stream.emit('doc_review_status_changed', { payload: { status: 'approved' }, groupId: 'f.0048', docId: 'd.0011-TR' })

    expect(changed).toEqual(['f.0051'])
    expect(other.frames).toEqual([
      { type: 'doc_review_status_changed', payload: { status: 'approved' }, groupId: 'f.0048', docId: 'd.0011-TR' },
    ])
    stopCanvas()
    stopOther()
  })

  it('a later subscriber on an open connection adds only its missing names and hears no earlier event', () => {
    const first = recordingSubscription(['qna_q_registered'])
    const stopFirst = hub('flowgate', first.subscription)
    const es = stream.events.connections[0]
    stream.open()
    stream.emit('qna_q_registered', { groupId: 'f.0048', docId: 'd.1' })

    const second = recordingSubscription(['qna_q_registered', 'test_run_finished'])
    const stopSecond = hub('flowgate', second.subscription)
    expect(stream.events.connections).toHaveLength(1)
    expect([stream.listened(es, 'qna_q_registered'), stream.listened(es, 'test_run_finished')]).toEqual([1, 1])
    // The hub keeps no frame: the second subscriber does not get the event it was not there for.
    expect(second.frames).toEqual([])

    stream.emit('qna_q_registered', { groupId: 'f.0048', docId: 'd.2' })
    stream.emit('test_run_finished', { payload: { run_id: 'r1' }, docId: 'd.3' })
    expect(first.frames.map((f) => f.docId)).toEqual(['d.1', 'd.2'])
    expect(second.frames.map((f) => [f.type, f.docId])).toEqual([
      ['qna_q_registered', 'd.2'],
      ['test_run_finished', 'd.3'],
    ])
    stopFirst()
    stopSecond()
  })

  it('closes the connection only when the last subscriber leaves; a new subscription opens a new one', () => {
    const stopCanvas = canvas('flowgate', { changed: () => {}, resync: () => {} })
    const stopOther = hub('flowgate', recordingSubscription(['ai_invoke_finished']).subscription)
    const es = stream.events.connections[0]

    stopCanvas()
    expect(es.closed).toBe(false)
    stopCanvas() // idempotent: does not take the other subscriber's count
    expect(es.closed).toBe(false)
    stopOther()
    expect(es.closed).toBe(true)
    expect(live()).toHaveLength(0)

    const again = recordingSubscription(['ai_invoke_finished'])
    const stopAgain = hub('flowgate', again.subscription)
    expect(stream.events.connections).toHaveLength(2)
    const second = stream.events.connections[1]
    second.open()
    // A fresh connection: its first open is not a reconnect.
    expect(again.resync).not.toHaveBeenCalled()
    // The closed connection's late events reach nobody.
    es.emit(serverFrame('ai_invoke_finished', {}, 'f.0048'), { event: 'ai_invoke_finished' })
    expect(again.frames).toEqual([])
    stopAgain()
    expect(second.closed).toBe(true)
  })

  it('opens one connection per project', () => {
    const stopA = hub('flowgate', recordingSubscription(['x']).subscription)
    const stopB = hub('other', recordingSubscription(['x']).subscription)
    const stopA2 = canvas('flowgate', { changed: () => {}, resync: () => {} })
    expect(stream.events.connections.map((es) => new URL(es.url).searchParams.get('project'))).toEqual(['flowgate', 'other'])
    stopA()
    stopA2()
    expect(stream.events.connections.map((es) => es.closed)).toEqual([true, false])
    stopB()
    expect(live()).toHaveLength(0)
  })

  it('reconnect: a drop resyncs every subscriber once; a closed stream reopens with the current token and all names', async () => {
    const canvasResync = vi.fn()
    const changed: string[] = []
    const stopCanvas = canvas('flowgate', { changed: (f) => changed.push(f), resync: canvasResync })
    const other = recordingSubscription(['doc_review_status_changed'])
    const stopOther = hub('flowgate', other.subscription)
    const first = stream.events.connections[0]
    stream.open()
    expect([canvasResync.mock.calls.length, other.resync.mock.calls.length]).toEqual([0, 0])

    // Interrupted: the hub closes it and opens a new one after the retry wait, which resyncs on its open.
    first.fail()
    expect(first.closed).toBe(true)
    await clock.advance(PROJECT_STREAM_RETRY_MS)
    await settle()
    const again = stream.events.connections[1]
    again.open()
    expect([canvasResync.mock.calls.length, other.resync.mock.calls.length]).toEqual([1, 1])
    expect(stream.events.connections).toHaveLength(2)

    // Closed (e.g. 401 on a rotated token): reopened after the retry wait with the new token.
    sessionStorage.setItem('fg_access_token', 'jwt-2')
    giveUp(again)
    expect(again.closed).toBe(true)
    // A subscriber joining while the reopen waits is listened for on the new connection.
    const late = recordingSubscription(['qna_answer_registered'])
    const stopLate = hub('flowgate', late.subscription)
    expect(stream.events.connections).toHaveLength(2)
    await clock.advance(PROJECT_STREAM_RETRY_MS - 1)
    await settle()
    expect(stream.events.connections).toHaveLength(2)
    await clock.advance(1)
    await settle()
    expect(stream.events.connections).toHaveLength(3)
    const second = stream.events.connections[2]
    expect(new URL(second.url).searchParams.get('token')).toBe('jwt-2')
    expect(
      ['graph_canvas_changed', 'flow_ownership_changed', 'doc_review_status_changed', 'qna_answer_registered'].map((t) =>
        stream.listened(second, t),
      ),
    ).toEqual([1, 1, 1, 1])

    second.open()
    expect([canvasResync.mock.calls.length, other.resync.mock.calls.length, late.resync.mock.calls.length]).toEqual([2, 2, 1])
    stream.emit('graph_canvas_changed', { payload: { flow_id: 'f.0049' }, groupId: 'f.0049' })
    stream.emit('doc_review_status_changed', { groupId: 'f.0048', docId: 'd.9' })
    stream.emit('qna_answer_registered', { groupId: 'f.0048', docId: 'd.10' })
    expect(changed).toEqual(['f.0049'])
    expect(other.frames.map((f) => f.docId)).toEqual(['d.9'])
    expect(late.frames.map((f) => f.docId)).toEqual(['d.10'])

    stopCanvas()
    stopOther()
    stopLate()
    expect(second.closed).toBe(true)
  })

  it('the last unsubscribe cancels a pending reopen', async () => {
    const stopCanvas = canvas('flowgate', { changed: () => {}, resync: () => {} })
    const stopOther = hub('flowgate', recordingSubscription(['x']).subscription)
    giveUp(stream.events.connections[0])
    stopCanvas()
    await clock.advance(PROJECT_STREAM_RETRY_MS * 2)
    await settle()
    expect(stream.events.connections).toHaveLength(2) // one subscriber left: reopened
    stopOther()
    expect(live()).toHaveLength(0)
    giveUp(stream.events.connections[1])
    await clock.advance(PROJECT_STREAM_RETRY_MS * 2)
    await settle()
    expect(stream.events.connections).toHaveLength(2)
  })

  it('a failing subscriber does not keep the event or the resync from the Canvas', async () => {
    const logs = consoleCapture(['error'])
    const stopBad = hub('flowgate', {
      events: ['graph_canvas_changed'],
      event: () => {
        throw new Error('boom')
      },
      resync: () => {
        throw new Error('boom')
      },
    })
    const changed: string[] = []
    const resync = vi.fn()
    const stopCanvas = canvas('flowgate', { changed: (f) => changed.push(f), resync })
    const es = stream.events.connections[0]
    stream.open()
    stream.emit('graph_canvas_changed', { payload: { flow_id: 'f.0051' }, groupId: 'f.0051' })
    es.fail()
    await clock.advance(PROJECT_STREAM_RETRY_MS)
    await settle()
    stream.open()
    expect(changed).toEqual(['f.0051'])
    expect(resync).toHaveBeenCalledTimes(1)
    expect(logs.messages('error')).toHaveLength(2)
    stopBad()
    stopCanvas()
  })

  it('passes a frame on as a signal only and drops unreadable data', () => {
    expect(parseProjectEvent('t', 'not json')).toBeNull()
    expect(parseProjectEvent('t', 'null')).toEqual({ type: 't', payload: {}, groupId: null, docId: null })
    expect(parseProjectEvent('t', JSON.stringify({ payload: 'x', group_id: 7, doc_id: '' }))).toEqual({
      type: 't',
      payload: {},
      groupId: null,
      docId: null,
    })
    const rec = recordingSubscription(['t'])
    const stop = hub('flowgate', rec.subscription)
    stream.events.connections[0].emit('not json', { event: 't' })
    expect(rec.frames).toEqual([])
    stop()
  })

  it('the store exposes the hub on the same connection as its Canvas subscription', () => {
    setActivePinia(createPinia())
    const store = useProjectStore()
    const stopCanvas = store.subscribeFlowCanvasChanges('flowgate', { changed: () => {}, resync: () => {} })
    const rec = recordingSubscription(['document_explorer_refresh'])
    const stopHub = store.subscribeProjectEvents('flowgate', rec.subscription)
    expect(stream.events.connections).toHaveLength(1)
    stream.emit('document_explorer_refresh', { groupId: 'f.0048', docId: 'd.1' })
    expect(rec.frames.map((f) => f.docId)).toEqual(['d.1'])
    stopCanvas()
    stopHub()
    expect(live()).toHaveLength(0)
  })
})
