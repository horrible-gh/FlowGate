import { deferred, type Deferred } from '@testkit/time/deferred'

// Answers requests at the network layer: it replaces XMLHttpRequest and fetch, so the real shared/api.ts (connection
// gate, token refresh, retries, per-path timeouts) and every feature api module run unchanged on top of it.

export interface RecordedRequest {
  method: string
  /** Path without the API base path, e.g. `/api/v1/projects`. */
  path: string
  query: Record<string, string>
  body: unknown
  authorization: string | null
  headers: Record<string, string>
  url: string
}

export type Reply =
  | { kind: 'response'; status: number; data?: unknown; headers?: Record<string, string> }
  | { kind: 'networkError' }
  | { kind: 'hold'; gate: Deferred<Reply> }

export type ReplyInput = Reply | ((request: RecordedRequest) => Reply)

export interface Hold {
  /** Register this as the reply of a route; every request that reaches it waits. */
  reply: Reply
  /** Answer all waiting requests (and later ones) with `reply`. */
  release: (reply: Reply) => void
}

export interface RouteHandle {
  route: string
  requests: RecordedRequest[]
}

interface RouteEntry extends RouteHandle {
  method: string
  segments: string[]
  replies: ReplyInput[]
  cursor: number
}

interface PendingTransport {
  cancel: () => void
}

const NETWORK_ERROR: Reply = { kind: 'networkError' }

const state = {
  installed: false,
  routes: [] as RouteEntry[],
  requests: [] as RecordedRequest[],
  unmatched: [] as RecordedRequest[],
  pending: new Set<PendingTransport>(),
  realXhr: undefined as unknown as typeof XMLHttpRequest,
  realFetch: undefined as unknown as typeof fetch,
}

const apiBasePath = (): string => {
  const base = (import.meta.env.VITE_API_BASE_URL as string | undefined) || 'http://127.0.0.1:8088/flowgate'
  return new URL(base, window.location.href).pathname.replace(/\/$/, '')
}

function describeRequest(url: string, method: string, headers: Record<string, string>, body: unknown): RecordedRequest {
  const parsed = new URL(url, window.location.href)
  const basePath = apiBasePath()
  const path = basePath && (parsed.pathname === basePath || parsed.pathname.startsWith(`${basePath}/`))
    ? parsed.pathname.slice(basePath.length) || '/'
    : parsed.pathname
  const authorization = Object.entries(headers).find(([name]) => name.toLowerCase() === 'authorization')?.[1] ?? null
  return {
    method: method.toUpperCase(),
    path,
    query: Object.fromEntries(parsed.searchParams.entries()),
    body: readBody(body),
    authorization,
    headers,
    url: parsed.href,
  }
}

function readBody(body: unknown): unknown {
  if (typeof body === 'string') {
    try { return JSON.parse(body) } catch { return body }
  }
  if (typeof URLSearchParams !== 'undefined' && body instanceof URLSearchParams) return Object.fromEntries(body.entries())
  if (typeof FormData !== 'undefined' && body instanceof FormData) return Object.fromEntries(body.entries())
  return body ?? null
}

function parseRoute(route: string): { method: string; segments: string[] } {
  const [method, ...rest] = route.trim().split(/\s+/)
  const path = rest.join(' ')
  if (!method || !path.startsWith('/')) throw new Error(`apiFake: a route reads "METHOD /path", got "${route}"`)
  return { method: method.toUpperCase(), segments: path.split('/').filter(Boolean) }
}

function matches(entry: RouteEntry, request: RecordedRequest): boolean {
  if (entry.method !== '*' && entry.method !== request.method) return false
  const actual = request.path.split('/').filter(Boolean)
  const last = entry.segments[entry.segments.length - 1]
  if (last === '*') {
    return actual.length >= entry.segments.length - 1
      && entry.segments.slice(0, -1).every((part, index) => part.startsWith(':') || part === actual[index])
  }
  return actual.length === entry.segments.length
    && entry.segments.every((part, index) => part.startsWith(':') || part === actual[index])
}

const routeFor = (request: RecordedRequest): RouteEntry | undefined =>
  [...state.routes].reverse().find((candidate) => matches(candidate, request))

async function replyOf(entry: RouteEntry, request: RecordedRequest): Promise<Reply> {
  const input = entry.replies[Math.min(entry.cursor, entry.replies.length - 1)]
  entry.cursor += 1
  let reply: Reply = typeof input === 'function' ? input(request) : input
  while (reply.kind === 'hold') reply = await reply.gate.promise
  return reply
}

const PERMISSION_ROUND = '/api/v1/me/capabilities'

/**
 * The combined permission read as the server gives it: each part is the reply the test set for the part's own route, so
 * a test says once what the server answers. Like the server it sends each part, a line of its own, once that part's
 * reply is there (`onText` gets the text so far). A test that sets the route itself decides the whole answer.
 */
async function permissionRound(request: RecordedRequest, onText?: (text: string) => void): Promise<Reply> {
  const { capability_project: project, projects, workspaces } = request.query
  const routes: [string, string, Record<string, string>][] = [['me', '/auth/me', {}]]
  if (project) routes.push(['project', `/api/v1/projects/${encodeURIComponent(project)}/capabilities`, {}])
  if (projects) routes.push(['projects', '/api/v1/projects', { status: 'active' }])
  if (workspaces) routes.push(['workspaces', '/api/v1/workspaces', {}])
  let text = ''
  let whole: Reply | undefined
  await Promise.all(routes.map(async ([name, path, query]) => {
    const single = { ...request, path, query }
    const entry = routeFor(single)
    const reply = entry ? await replyOf(entry, single) : undefined
    // A session the server refuses, or a server that is not there, gives no further parts.
    if (reply?.kind === 'networkError' || (reply?.kind === 'response' && reply.status === 401)) whole ??= reply
    if (whole) return
    const part = reply?.kind === 'response' ? { status: reply.status, body: reply.data ?? null } : { status: 500, body: null }
    text += `${text ? ',' : '{'}${JSON.stringify(name)}:${JSON.stringify(part)}\n`
    onText?.(text)
  }))
  return whole ?? { kind: 'response', status: 200, data: `${text}}`, headers: { 'content-type': 'application/json' } }
}

async function answer(request: RecordedRequest, onText?: (text: string) => void): Promise<Reply> {
  state.requests.push(request)
  const entry = routeFor(request)
  if (request.method === 'GET' && request.path === PERMISSION_ROUND && (!entry || entry.segments.at(-1) === '*')) {
    return permissionRound(request, onText)
  }
  if (!entry) {
    state.unmatched.push(request)
    return NETWORK_ERROR
  }
  entry.requests.push(request)
  return replyOf(entry, request)
}

const bodyText = (data: unknown): string => {
  if (data === undefined || data === null) return ''
  return typeof data === 'string' ? data : JSON.stringify(data)
}

class FakeXMLHttpRequest {
  static readonly UNSENT = 0
  static readonly OPENED = 1
  static readonly HEADERS_RECEIVED = 2
  static readonly LOADING = 3
  static readonly DONE = 4

  readyState = 0
  status = 0
  statusText = ''
  response: unknown = ''
  responseText = ''
  responseType: XMLHttpRequestResponseType = ''
  responseURL = ''
  timeout = 0
  withCredentials = false
  upload = { addEventListener() {}, removeEventListener() {} }

  onloadend: ((event: Event) => void) | null = null
  onload: ((event: Event) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  onabort: ((event: Event) => void) | null = null
  ontimeout: ((event: Event) => void) | null = null
  onreadystatechange: ((event: Event) => void) | null = null
  onprogress: ((event: Event) => void) | null = null

  private method = 'GET'
  private url = ''
  private headers: Record<string, string> = {}
  private responseHeaders: Record<string, string> = {}
  private listeners = new Map<string, Set<(event: Event) => void>>()
  private finished = false
  private timer: ReturnType<typeof setTimeout> | null = null
  private transport: PendingTransport = { cancel: () => this.stop() }

  open(method: string, url: string | URL): void {
    this.method = method
    this.url = String(url)
    this.responseURL = this.url
    this.readyState = 1
  }

  setRequestHeader(name: string, value: string): void {
    this.headers[name] = value
  }

  getAllResponseHeaders(): string {
    return Object.entries(this.responseHeaders).map(([name, value]) => `${name}: ${value}\r\n`).join('')
  }

  getResponseHeader(name: string): string | null {
    const key = Object.keys(this.responseHeaders).find((candidate) => candidate.toLowerCase() === name.toLowerCase())
    return key ? this.responseHeaders[key]! : null
  }

  overrideMimeType(): void {}

  addEventListener(type: string, listener: (event: Event) => void): void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set())
    this.listeners.get(type)!.add(listener)
  }

  removeEventListener(type: string, listener: (event: Event) => void): void {
    this.listeners.get(type)?.delete(listener)
  }

  send(body?: unknown): void {
    const request = describeRequest(this.url, this.method, this.headers, body)
    state.pending.add(this.transport)
    if (this.timeout > 0) {
      this.timer = setTimeout(() => this.end(() => this.fire(['timeout', 'loadend'])), this.timeout)
    }
    void answer(request, (text) => this.receive(text)).then((reply) => this.end(() => this.complete(reply)))
  }

  abort(): void {
    if (this.finished || this.readyState < 1) return
    this.end(() => this.fire(['abort', 'loadend']))
  }

  private stop(): void {
    this.finished = true
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
    state.pending.delete(this.transport)
  }

  private end(deliver: () => void): void {
    if (this.finished) return
    this.stop()
    deliver()
  }

  private receive(text: string): void {
    if (this.finished) return
    this.status = 200
    this.readyState = 3
    this.responseText = text
    this.response = text
    this.fire(['progress'])
  }

  private complete(reply: Reply): void {
    if (reply.kind !== 'response') {
      this.fire(['error', 'loadend'])
      return
    }
    this.status = reply.status
    this.statusText = String(reply.status)
    const data = reply.data
    const isJson = data !== undefined && data !== null && typeof data !== 'string' && !(data instanceof Blob)
    this.responseHeaders = { ...(isJson ? { 'content-type': 'application/json' } : {}), ...reply.headers }
    if (this.responseType === 'blob') {
      this.response = data instanceof Blob ? data : new Blob([bodyText(data)])
    } else {
      this.responseText = bodyText(data)
      this.response = this.responseText
    }
    this.readyState = 4
    this.fire(['readystatechange', 'load', 'loadend'])
  }

  private fire(types: string[]): void {
    for (const type of types) {
      const event = type === 'progress' ? new ProgressEvent(type, { loaded: this.responseText.length }) : new Event(type)
      Object.defineProperty(event, 'target', { value: this })
      const handler = (this as unknown as Record<string, unknown>)[`on${type}`]
      if (typeof handler === 'function') (handler as (event: Event) => void).call(this, event)
      this.listeners.get(type)?.forEach((listener) => listener.call(this, event))
    }
  }
}

function fakeFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const source = typeof input === 'string' || input instanceof URL ? undefined : input
  const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
  const headers: Record<string, string> = {}
  new Headers(init.headers ?? source?.headers).forEach((value, name) => { headers[name] = value })
  const request = describeRequest(url, init.method ?? source?.method ?? 'GET', headers, init.body)
  const signal = init.signal ?? source?.signal ?? null
  return new Promise<Response>((resolve, reject) => {
    const transport: PendingTransport = { cancel: () => { state.pending.delete(transport) } }
    state.pending.add(transport)
    const abort = () => {
      transport.cancel()
      reject(new DOMException('The operation was aborted.', 'AbortError'))
    }
    if (signal?.aborted) return abort()
    signal?.addEventListener('abort', abort, { once: true })
    void answer(request).then((reply) => {
      if (!state.pending.has(transport)) return
      transport.cancel()
      signal?.removeEventListener('abort', abort)
      if (reply.kind !== 'response') return reject(new TypeError('Failed to fetch'))
      const empty = reply.status === 204 || reply.status === 205 || reply.status === 304
      const headersInit = { ...(typeof reply.data === 'object' && reply.data !== null ? { 'content-type': 'application/json' } : {}), ...reply.headers }
      resolve(new Response(empty ? null : bodyText(reply.data), { status: reply.status, headers: headersInit }))
    })
  })
}

const unmatchedReport = (): string | null => {
  if (state.unmatched.length === 0) return null
  const lines = state.unmatched.map((request) => `  ${request.method} ${request.path}`)
  return `apiFake: ${state.unmatched.length} request(s) had no reply set:\n${lines.join('\n')}`
}

export const apiFake = {
  /** Set the reply of "METHOD /path/:param". Several replies are used one after another, the last one repeating. A later `on` for the same route wins. */
  on(route: string, ...replies: ReplyInput[]): RouteHandle {
    if (replies.length === 0) throw new Error(`apiFake: no reply given for "${route}"`)
    const { method, segments } = parseRoute(route)
    const entry: RouteEntry = { route, method, segments, replies, cursor: 0, requests: [] }
    state.routes.push(entry)
    return entry
  },

  /** A success reply. */
  ok(data?: unknown, status = 200, headers?: Record<string, string>): Reply {
    return { kind: 'response', status, data, headers }
  },

  /** A reply that waits until `release` is called. */
  hold(): Hold {
    const gate = deferred<Reply>()
    return { reply: { kind: 'hold', gate }, release: (reply) => gate.resolve(reply) }
  },

  /** Every request received so far, in order. */
  get requests(): RecordedRequest[] {
    return state.requests
  },

  /** The received requests as "METHOD /path" lines, in order. */
  sequence(): string[] {
    return state.requests.map((request) => `${request.method} ${request.path}`)
  },

  /** Requests that matched no route; the test fails at its end unless they are taken with `takeUnmatched`. */
  get unmatched(): RecordedRequest[] {
    return state.unmatched
  },

  /** Throws when a request had no reply set. The setup runs this after every test. */
  assertNoUnmatched(): void {
    const report = unmatchedReport()
    if (report) throw new Error(report)
  },

  /** Return the requests that had no reply and forget them, so a test that checks the failure does not fail itself. */
  takeUnmatched(): RecordedRequest[] {
    return state.unmatched.splice(0)
  },

  /** Replace XMLHttpRequest and fetch. The setup calls this before every test. */
  install(): void {
    if (state.installed) return
    state.installed = true
    state.realXhr = globalThis.XMLHttpRequest
    state.realFetch = globalThis.fetch
    globalThis.XMLHttpRequest = FakeXMLHttpRequest as unknown as typeof XMLHttpRequest
    globalThis.fetch = fakeFetch as unknown as typeof fetch
  },

  /** Discard per-test replies and pending transports without ever exposing the real network. */
  reset(): void {
    state.pending.forEach((transport) => transport.cancel())
    state.pending.clear()
    state.routes = []
    state.requests = []
    state.unmatched = []
  },

  /** Restore the browser only when explicitly requested by a standalone harness. */
  uninstall(): void {
    apiFake.reset()
    if (!state.installed) return
    state.installed = false
    globalThis.XMLHttpRequest = state.realXhr
    globalThis.fetch = state.realFetch
  },
}
