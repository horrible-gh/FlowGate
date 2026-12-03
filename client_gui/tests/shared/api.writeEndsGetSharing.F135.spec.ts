/**
 * F135: deleting a workspace showed the "deleted" toast but the list still held it. The DELETE starts a permission
 * round that re-reads GET /api/v1/workspaces in the same tick; the server reads that list before the DELETE commits.
 * The DELETE answers first, the screen re-reads the list, and getRequest used to hand it the still-pending pre-delete
 * GET. After any write settles, a later GET must go to the server again.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { vi } from 'vitest'
import type { AxiosResponse, InternalAxiosRequestConfig } from 'axios'

let restoreAdapter: (() => void) | null = null

type Pending = { method: string; url: string; answer: (data: unknown, status?: number) => void }

async function stack() {
  vi.resetModules()
  const apiModule = await import('@shared/api')
  const api = apiModule.default
  const originalAdapter = api.defaults.adapter
  const pending: Pending[] = []
  const sent: string[] = []
  api.defaults.adapter = (config: InternalAxiosRequestConfig) => new Promise<AxiosResponse>((resolve, reject) => {
    const method = String(config.method).toUpperCase()
    sent.push(`${method} ${config.url}`)
    pending.push({
      method,
      url: String(config.url),
      answer: (data, status = 200) => {
        const response = { data, status, statusText: String(status), headers: {}, config }
        if (status >= 400) reject(Object.assign(new Error(`HTTP ${status}`), { config, response, isAxiosError: true }))
        else resolve(response)
      },
    })
  })
  restoreAdapter = () => { api.defaults.adapter = originalAdapter }
  // let the request interceptors hand the calls to the adapter
  const flush = async (count: number) => {
    for (let i = 0; i < 50 && pending.length < count; i += 1) await new Promise((r) => setTimeout(r, 0))
  }
  const take = (method: string, url: string) => {
    const i = pending.findIndex((p) => p.method === method && p.url === url)
    if (i < 0) throw new Error(`no pending ${method} ${url}`)
    return pending.splice(i, 1)[0]!
  }
  return { apiModule, sent, pending, flush, take }
}

afterEach(() => {
  restoreAdapter?.()
  restoreAdapter = null
  vi.resetModules()
})

const LIST = '/api/v1/workspaces'

describe('shared/api getRequest — a settled write ends sharing of GETs already on the wire', () => {
  it('re-reading the list after a DELETE does not join the GET sent before the DELETE answered', async () => {
    const { apiModule, sent, flush, take } = await stack()
    const stale = apiModule.getRequest(LIST)
    const del = apiModule.deleteRequest('/api/v1/workspaces/test')
    await flush(2)
    take('DELETE', '/api/v1/workspaces/test').answer({ ok: true })
    await del
    const fresh = apiModule.getRequest(LIST)
    await flush(2)
    expect(sent).toEqual([`GET ${LIST}`, 'DELETE /api/v1/workspaces/test', `GET ${LIST}`])
    // the old GET answers last with the pre-delete list; it still goes to its own caller only
    take('GET', LIST).answer({ items: ['default', 'test'] })
    take('GET', LIST).answer({ items: ['default'] })
    expect((await stale).data).toEqual({ items: ['default', 'test'] })
    expect((await fresh).data).toEqual({ items: ['default'] })
  })

  it('the same holds after POST, PUT and PATCH, and after a write that failed', async () => {
    const { apiModule, sent, flush, take } = await stack()
    const writes: Array<[string, string, () => Promise<unknown>, number]> = [
      ['POST', '/api/v1/workspaces', () => apiModule.postRequest('/api/v1/workspaces', {}), 200],
      ['PUT', '/api/v1/workspaces/a', () => apiModule.putRequest('/api/v1/workspaces/a', {}), 200],
      ['PATCH', '/api/v1/workspaces/a', () => apiModule.patchRequest('/api/v1/workspaces/a', {}), 200],
      ['DELETE', '/api/v1/workspaces/b', () => apiModule.deleteRequest('/api/v1/workspaces/b'), 409],
    ]
    for (const [method, url, write, status] of writes) {
      sent.length = 0
      const before = apiModule.getRequest(LIST)
      const call = write()
      await flush(2)
      take(method, url).answer({}, status)
      await call.catch(() => undefined)
      const after = apiModule.getRequest(LIST)
      await flush(2)
      expect(sent, method).toEqual([`GET ${LIST}`, `${method} ${url}`, `GET ${LIST}`])
      take('GET', LIST).answer({ n: 1 })
      take('GET', LIST).answer({ n: 2 })
      await Promise.all([before, after])
    }
  })

  it('identical GETs with no write in between still share one call, and the old call settling keeps the new entry', async () => {
    const { apiModule, sent, flush, take } = await stack()
    const a = apiModule.getRequest(LIST)
    const b = apiModule.getRequest(LIST)
    await flush(1)
    expect(sent).toEqual([`GET ${LIST}`])
    const del = apiModule.deleteRequest('/api/v1/workspaces/x')
    await flush(2)
    take('DELETE', '/api/v1/workspaces/x').answer({})
    await del
    const c = apiModule.getRequest(LIST)
    await flush(2)
    // the pre-delete call settles; the post-delete call must stay shareable
    take('GET', LIST).answer({ n: 'old' })
    expect((await a).data).toEqual({ n: 'old' })
    expect(await b).toBe(await a)
    const d = apiModule.getRequest(LIST)
    await new Promise((r) => setTimeout(r, 0))
    expect(sent.filter((s) => s.startsWith('GET'))).toHaveLength(2)
    take('GET', LIST).answer({ n: 'new' })
    expect(await d).toBe(await c)
  })
})
