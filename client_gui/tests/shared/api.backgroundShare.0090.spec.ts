/**
 * 0090 (F90-28): a background read (the designer bell's poll) shares its answer with an identical GET the person
 * asks for while it is still on the wire, but the person's GET must still report a request leaving — that report
 * is what starts the permission round (shared/permissions/requestSignal.ts).
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AxiosResponse, InternalAxiosRequestConfig } from 'axios'

let restoreAdapter: (() => void) | null = null
let stopListening: (() => void) | null = null

async function stack() {
  vi.resetModules()
  const apiModule = await import('@shared/api')
  const { onRequestLeaving } = await import('@shared/permissions/requestSignal')
  const api = apiModule.default
  const originalAdapter = api.defaults.adapter
  const sent: string[] = []
  const pending: Array<() => void> = []
  api.defaults.adapter = (config: InternalAxiosRequestConfig) => new Promise<AxiosResponse>((resolve) => {
    sent.push(String(config.url))
    pending.push(() => resolve({ data: { url: config.url }, status: 200, statusText: 'OK', headers: {}, config }))
  })
  restoreAdapter = () => { api.defaults.adapter = originalAdapter }
  const signals: string[] = []
  stopListening = onRequestLeaving((path) => { signals.push(path) })
  const settle = async () => {
    // let the request interceptors hand the call to the adapter
    for (let i = 0; i < 20 && pending.length === 0; i += 1) await new Promise((r) => setTimeout(r, 0))
    while (pending.length) pending.shift()!()
  }
  return { getRequest: apiModule.getRequest, sent, signals, settle }
}

afterEach(() => {
  stopListening?.()
  stopListening = null
  restoreAdapter?.()
  restoreAdapter = null
  vi.resetModules()
})

const PATH = '/api/v1/ai-invoke/active-all'

describe('shared/api getRequest — background reads and the request-leaving signal', () => {
  it('a background GET alone does not report a request leaving', async () => {
    const { getRequest, sent, signals, settle } = await stack()
    const bg = getRequest(PATH, {}, { background: true })
    await settle()
    await bg
    expect(sent).toEqual([PATH])
    expect(signals).toEqual([])
  })

  it('the person joining a background GET already in flight shares the answer and still reports once', async () => {
    const { getRequest, sent, signals, settle } = await stack()
    const bg = getRequest(PATH, {}, { background: true })
    const person = getRequest(PATH)
    const person2 = getRequest(PATH)
    expect(signals).toEqual([PATH])
    await settle()
    const [a, b, c] = await Promise.all([bg, person, person2])
    expect(sent).toEqual([PATH])
    expect(b).toBe(a)
    expect(c).toBe(a)
    expect(signals).toEqual([PATH])
  })

  it('the same holds for the feed and open-question reads with params', async () => {
    const { getRequest, sent, signals, settle } = await stack()
    const feed = '/api/v1/projects/opa1128/notifications'
    const bgFeed = getRequest(feed, { limit: 50 }, { background: true })
    const bgQ = getRequest('/api/v1/q', { project_id: 'opa1128' }, { background: true })
    const personFeed = getRequest(feed, { limit: 50 })
    const personQ = getRequest('/api/v1/q', { project_id: 'opa1128' })
    await settle()
    await Promise.all([bgFeed, bgQ, personFeed, personQ])
    expect(sent).toEqual([feed, '/api/v1/q'])
    expect(signals).toEqual([feed, '/api/v1/q'])
  })

  it('a background GET joining the person\'s GET adds no second report; two person GETs share one report', async () => {
    const { getRequest, sent, signals, settle } = await stack()
    const person = getRequest(PATH)
    const person2 = getRequest(PATH)
    const bg = getRequest(PATH, {}, { background: true })
    await settle()
    await Promise.all([person, person2, bg])
    expect(sent).toEqual([PATH])
    expect(signals).toEqual([PATH])
  })

  it('once the shared call settles, the next person GET goes out and reports again', async () => {
    const { getRequest, sent, signals, settle } = await stack()
    const bg = getRequest(PATH, {}, { background: true })
    await settle()
    await bg
    const person = getRequest(PATH)
    await settle()
    await person
    expect(sent).toEqual([PATH, PATH])
    expect(signals).toEqual([PATH])
  })
})
