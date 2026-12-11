import { afterEach, describe, expect, it } from 'vitest'
import { getRequest } from '@shared/api'
import { onRequestLeaving } from '@shared/permissions/requestSignal'
import { apiFake } from '@testkit/network/apiFake'

// A background read (a timer refreshing something already on show) shares its answer with an identical read the person
// asks for while it is on the wire, but the person's read must still report a request leaving: that report starts the
// permission round.

const PATH = '/api/v1/ai-invoke/active-all'

let stopListening: (() => void) | null = null

/** The paths the api layer reports as leaving, in order. */
function listen(): string[] {
  const signals: string[] = []
  stopListening = onRequestLeaving((path) => { signals.push(path) })
  return signals
}

afterEach(() => {
  stopListening?.()
  stopListening = null
})

describe('background reads and the request-leaving signal', () => {
  it('does not report a request leaving for a background read alone', async () => {
    const signals = listen()
    apiFake.on(`GET ${PATH}`, apiFake.ok({ runs: [] }))

    await getRequest(PATH, {}, { background: true })

    expect(apiFake.sequence()).toEqual([`GET ${PATH}`])
    expect(signals).toEqual([])
  })

  it('shares the answer with the person joining a background read and reports once', async () => {
    const signals = listen()
    apiFake.on(`GET ${PATH}`, apiFake.ok({ runs: ['r1'] }))

    const background = getRequest(PATH, {}, { background: true })
    const person = getRequest(PATH)
    const personAgain = getRequest(PATH)
    expect(signals).toEqual([PATH])
    const [first, second, third] = await Promise.all([background, person, personAgain])

    expect(apiFake.sequence()).toEqual([`GET ${PATH}`])
    expect(second).toBe(first)
    expect(third).toBe(first)
    expect(signals).toEqual([PATH])
  })

  it('shares and reports the same way for reads with query parameters', async () => {
    const signals = listen()
    const feed = '/api/v1/projects/opa1128/notifications'
    apiFake.on(`GET ${feed}`, apiFake.ok({ items: [] }))
    apiFake.on('GET /api/v1/q', apiFake.ok({ items: [] }))

    const backgroundFeed = getRequest(feed, { limit: 50 }, { background: true })
    const backgroundQuestions = getRequest('/api/v1/q', { project_id: 'opa1128' }, { background: true })
    const personFeed = getRequest(feed, { limit: 50 })
    const personQuestions = getRequest('/api/v1/q', { project_id: 'opa1128' })
    await Promise.all([backgroundFeed, backgroundQuestions, personFeed, personQuestions])

    expect(apiFake.sequence()).toEqual([`GET ${feed}`, 'GET /api/v1/q'])
    expect(apiFake.requests.map((request) => request.query)).toEqual([{ limit: '50' }, { project_id: 'opa1128' }])
    expect(signals).toEqual([feed, '/api/v1/q'])
  })

  it('adds no second report when a background read joins the person read, and two person reads share one report', async () => {
    const signals = listen()
    apiFake.on(`GET ${PATH}`, apiFake.ok({ runs: [] }))

    const person = getRequest(PATH)
    const personAgain = getRequest(PATH)
    const background = getRequest(PATH, {}, { background: true })
    await Promise.all([person, personAgain, background])

    expect(apiFake.sequence()).toEqual([`GET ${PATH}`])
    expect(signals).toEqual([PATH])
  })

  it('sends the next person read and reports again once the shared call has settled', async () => {
    const signals = listen()
    apiFake.on(`GET ${PATH}`, apiFake.ok({ runs: [] }))

    await getRequest(PATH, {}, { background: true })
    await getRequest(PATH)

    expect(apiFake.sequence()).toEqual([`GET ${PATH}`, `GET ${PATH}`])
    expect(signals).toEqual([PATH])
  })
})
