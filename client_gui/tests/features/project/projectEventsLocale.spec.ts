/**
 * The project event stream names the screen's language in its URL: a language change replaces the stream, and every
 * subscriber reads again in the new language.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { subscribeProjectEvents, type ProjectEventSubscription } from '@/features/project/projectEvents'
import type { FakeEventSource } from '@testkit/browser/eventSourceFake'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { recordingSubscription } from '@testkit/seed/features/project/projectHubStreams'
import { settle } from '@testkit/time/settle'

let stream: ProjectEventFrames
const stops: Array<() => void> = []

function hub(projectId: string, subscription: ProjectEventSubscription) {
  const stop = subscribeProjectEvents(projectId, subscription)
  stops.push(stop)
  return stop
}

const live = () => stream.connections()

describe('project stream follows the screen language', () => {
  const localeOf = (es: FakeEventSource) => new URL(es.url).searchParams.get('locale')
  let before: typeof i18n.global.locale.value

  beforeEach(() => {
    stream = projectEventFrames()
    sessionStorage.setItem('fg_access_token', 'jwt-1')
    before = i18n.global.locale.value
    i18n.global.locale.value = 'ko'
  })
  afterEach(() => {
    for (const stop of stops.splice(0)) stop()
    i18n.global.locale.value = before
  })

  it('a language change replaces an open stream and resyncs every subscriber once', async () => {
    const a = recordingSubscription(['x'])
    const b = recordingSubscription(['y'])
    hub('flowgate', a.subscription)
    hub('flowgate', b.subscription)
    stream.open()
    expect(live().map(localeOf)).toEqual(['ko'])

    for (const [index, locale] of (['en', 'ja'] as const).entries()) {
      i18n.global.locale.value = locale
      await settle()
      expect(live().map(localeOf)).toEqual([locale])
      live()[0].open()
      expect([a.resync.mock.calls.length, b.resync.mock.calls.length]).toEqual([index + 1, index + 1])
    }
    expect(stream.events.connections).toHaveLength(3)
  })

  it('a language change before the first open resyncs on that open', async () => {
    const a = recordingSubscription(['x'])
    hub('flowgate', a.subscription)
    i18n.global.locale.value = 'en'
    await settle()

    expect(live().map(localeOf)).toEqual(['en'])
    live()[0].open()
    expect(a.resync).toHaveBeenCalledTimes(1)
  })

  it('a language change after the last unsubscribe opens nothing', async () => {
    hub('flowgate', recordingSubscription(['x']).subscription)()
    i18n.global.locale.value = 'en'
    await settle()

    expect(stream.events.connections).toHaveLength(1)
  })
})
