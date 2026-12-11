// Records what the page passes to `fetch` (the options apiFake does not keep, such as `keepalive`) and can make one call
// throw at once. Every call still goes on to apiFake. Start it inside the test; apiFake puts the real fetch back afterwards.
export interface FetchCall {
  url: string
  init: RequestInit | undefined
}

export interface FetchCapture {
  /** Every `fetch` call since the capture started, in call order. A call is recorded when the page makes it, before any reply. */
  calls: FetchCall[]
  /** The next `fetch` call throws `error` at once instead of returning a promise; later calls are answered by apiFake. */
  throwOnce: (error?: Error) => void
}

export function fetchCapture(): FetchCapture {
  const inner = globalThis.fetch
  const calls: FetchCall[] = []
  let failure: Error | null = null
  globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: typeof input === 'string' ? input : input instanceof URL ? input.href : input.url, init })
    if (failure) {
      const error = failure
      failure = null
      throw error
    }
    return inner(input, init)
  }) as typeof fetch
  return { calls, throwOnce: (error = new Error('offline')) => { failure = error } }
}
