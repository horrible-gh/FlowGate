/**
 * The project event hub follows the session's connection signals. The stream's URL pins the token it was opened
 * with, so a token refresh, the browser going online and the tab being shown again replace a stream that is not
 * open (retried by the browser on the old URL, or closed and waiting for its reopen) with one carrying the current
 * token. Every subscriber is kept, each resyncs once on the new stream's open, and an open stream is left alone.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { PROJECT_STREAM_RETRY_MS, subscribeProjectEvents, type ProjectEventSubscription } from '@/features/project/projectEvents'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { giveUp, recordingSubscription } from '@testkit/seed/features/project/projectHubStreams'
import { pageVisibility } from '@testkit/seed/shared/pageVisibility'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import type { FakeEventSource } from '@testkit/browser/eventSourceFake'

let stream: ProjectEventFrames
let clock: FakeClock
const stops: Array<() => void> = []

function hub(projectId: string, subscription: ProjectEventSubscription) {
  const stop = subscribeProjectEvents(projectId, subscription)
  stops.push(stop)
  return stop
}

const live = () => stream.connections()
const tokenOf = (es: FakeEventSource) => new URL(es.url).searchParams.get('token')

function rotate(token: string) {
  sessionStorage.setItem('fg_access_token', token)
  window.dispatchEvent(new CustomEvent('fg:access_token_refreshed', { detail: { token } }))
}

describe('project stream follows token refresh, online and visibility', () => {
  beforeEach(() => {
    clock = fakeClock()
    stream = projectEventFrames()
    sessionStorage.setItem('fg_access_token', 'jwt-1')
  })
  afterEach(() => {
    for (const stop of stops.splice(0)) stop()
  })

  it('a rotation while the browser retries the old URL replaces the stream with the new token and resyncs once', () => {
    const a = recordingSubscription(['doc_review_status_changed'])
    const b = recordingSubscription(['graph_canvas_changed'])
    hub('flowgate', a.subscription)
    hub('flowgate', b.subscription)
    const first = stream.events.connections[0]
    stream.open()
    first.fail()
    expect(stream.events.connections).toHaveLength(1) // the same token: the browser retries on its own

    rotate('jwt-2')

    expect(first.closed).toBe(true)
    expect(live()).toHaveLength(1)
    const second = live()[0]
    expect(tokenOf(second)).toBe('jwt-2')
    // Every subscriber is kept: each name is listened once on the new stream.
    expect([stream.listened(second, 'doc_review_status_changed'), stream.listened(second, 'graph_canvas_changed')]).toEqual([1, 1])
    expect([a.resync.mock.calls.length, b.resync.mock.calls.length]).toEqual([0, 0])

    second.open()
    expect([a.resync.mock.calls.length, b.resync.mock.calls.length]).toEqual([1, 1])
    // The old stream's late callbacks reach nobody.
    first.open()
    first.emit({ payload: {}, doc_id: 'old' }, { event: 'doc_review_status_changed' })
    expect(a.resync).toHaveBeenCalledTimes(1)
    expect(a.frames).toEqual([])
    second.emit({ payload: {}, doc_id: 'new' }, { event: 'doc_review_status_changed' })
    expect(a.frames.map((f) => f.docId)).toEqual(['new'])
  })

  it('a rotation while a closed stream waits for its reopen opens the new one at once and clears the wait', async () => {
    const a = recordingSubscription(['x'])
    hub('flowgate', a.subscription)
    const first = stream.events.connections[0]
    stream.open()
    giveUp(first)
    expect(live()).toHaveLength(0)

    rotate('jwt-2')
    expect(stream.events.connections).toHaveLength(2)
    expect(tokenOf(stream.events.connections[1])).toBe('jwt-2')

    // The cleared reopen does not open a second stream.
    await clock.advance(PROJECT_STREAM_RETRY_MS * 3)
    await settle()
    expect(stream.events.connections).toHaveLength(2)
    stream.events.connections[1].open()
    expect(a.resync).toHaveBeenCalledTimes(1)
  })

  it('an open stream is kept on a rotation (the server checks the token on connect only)', () => {
    const a = recordingSubscription(['x'])
    hub('flowgate', a.subscription)
    stream.open()

    rotate('jwt-2')
    rotate('jwt-3')

    expect(stream.events.connections).toHaveLength(1)
    expect(a.resync).not.toHaveBeenCalled()
    // Its next drop reconnects with the current token right away, not on the old URL.
    stream.events.connections[0].fail()
    expect(stream.events.connections).toHaveLength(2)
    expect(tokenOf(stream.events.connections[1])).toBe('jwt-3')
    stream.events.connections[1].open()
    expect(a.resync).toHaveBeenCalledTimes(1)
  })

  it('a rotation signal heard twice (own + sibling tab) replaces the stream once', () => {
    hub('flowgate', recordingSubscription(['x']).subscription)
    stream.open()
    stream.events.connections[0].fail()

    rotate('jwt-2')
    rotate('jwt-2')
    window.dispatchEvent(new CustomEvent('fg:access_token_refreshed', { detail: { token: 'jwt-2' } }))

    expect(stream.events.connections).toHaveLength(2)
    expect(live()).toHaveLength(1)
  })

  it('online and a return to the tab reopen a stream that is not open at once; hidden and open streams are left', async () => {
    const page = pageVisibility()
    const a = recordingSubscription(['x'])
    hub('flowgate', a.subscription)
    stream.open()

    window.dispatchEvent(new Event('online'))
    page.show()
    expect(stream.events.connections).toHaveLength(1) // open: nothing to do

    giveUp(stream.events.connections[0])
    page.hide()
    expect(stream.events.connections).toHaveLength(1)

    window.dispatchEvent(new Event('online'))
    expect(stream.events.connections).toHaveLength(2)
    await clock.advance(PROJECT_STREAM_RETRY_MS * 2)
    await settle()
    expect(stream.events.connections).toHaveLength(2) // the cleared reopen stays cleared

    giveUp(stream.events.connections[1])
    page.show()
    expect(stream.events.connections).toHaveLength(3)
    expect(live()).toHaveLength(1)
    stream.events.connections[2].open()
    expect(a.resync).toHaveBeenCalledTimes(3) // online + visible refresh even an open connection
  })

  it('a stream whose first attempt failed resyncs on its first open (what was read meanwhile may be stale)', async () => {
    const a = recordingSubscription(['x'])
    hub('flowgate', a.subscription)
    giveUp(stream.events.connections[0])
    await clock.advance(PROJECT_STREAM_RETRY_MS)
    await settle()
    stream.events.connections[1].open()
    expect(a.resync).toHaveBeenCalledTimes(1)
  })

  it('one signal replaces each project hub once', () => {
    hub('flowgate', recordingSubscription(['x']).subscription)
    hub('other', recordingSubscription(['x']).subscription)
    for (const es of stream.events.connections) giveUp(es)

    rotate('jwt-2')

    expect(live().map((es) => [new URL(es.url).searchParams.get('project'), tokenOf(es)])).toEqual([
      ['flowgate', 'jwt-2'],
      ['other', 'jwt-2'],
    ])
  })
})
