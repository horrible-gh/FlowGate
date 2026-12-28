import { vi } from 'vitest'

type Rows = Map<string, unknown>
interface FakeRequest { result: unknown; onsuccess: (() => void) | null; onerror: (() => void) | null; onupgradeneeded: (() => void) | null }

// One database for the whole spec file: the product opens it once and holds on to it.
const stores = new Map<string, Rows>()

function answer(work: (request: FakeRequest) => void): FakeRequest {
  const request: FakeRequest = { result: undefined, onsuccess: null, onerror: null, onupgradeneeded: null }
  queueMicrotask(() => {
    work(request)
    request.onsuccess?.()
  })
  return request
}

const database = {
  createObjectStore: (name: string) => { stores.set(name, new Map()) },
  transaction(name: string) {
    const rows = stores.get(name)!
    const transaction = {
      oncomplete: null as (() => void) | null,
      objectStore: () => ({
        put: (value: unknown, key: string) => answer(() => { rows.set(key, value) }),
        get: (key: string) => answer((request) => { request.result = rows.get(key) }),
        delete: (key: string) => answer(() => { rows.delete(key) }),
      }),
    }
    // After the requests made right after this call have been answered.
    void Promise.resolve().then(() => undefined).then(() => transaction.oncomplete?.())
    return transaction
  },
}

/** `indexedDB` kept in memory, empty at first: put, get and delete by key. `kept()` = the values it holds now. */
export function indexedDbFake(): { kept: () => unknown[] } {
  for (const rows of stores.values()) rows.clear()
  vi.stubGlobal('indexedDB', {
    open: () => answer((request) => {
      request.result = database
      if (!stores.size) request.onupgradeneeded?.()
    }),
  })
  return { kept: () => [...stores.values()].flatMap((rows) => [...rows.values()]) }
}
