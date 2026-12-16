import { vi } from 'vitest'

export interface Navigation {
  kind: 'href' | 'assign' | 'replace' | 'reload'
  url: string
}

export interface LocationFake {
  /** Every move the page asked for, oldest first. Nothing really navigates. */
  navigations: Navigation[]
  /** Change the current address without recording a navigation (the person moved there). */
  set: (url: string) => void
}

/** `window.location` kept in memory. `url` is the starting address (default: the current one). */
export function locationFake(url: string = window.location.href): LocationFake {
  let current = new URL(url, window.location.href)
  const navigations: Navigation[] = []
  const go = (kind: Navigation['kind'], target: string | URL) => {
    current = new URL(String(target), current)
    navigations.push({ kind, url: current.href })
  }
  const location = {
    get href() { return current.href },
    set href(value: string) { go('href', value) },
    get origin() { return current.origin },
    get protocol() { return current.protocol },
    get host() { return current.host },
    get hostname() { return current.hostname },
    get port() { return current.port },
    get pathname() { return current.pathname },
    get search() { return current.search },
    get hash() { return current.hash },
    assign: (target: string | URL) => go('assign', target),
    replace: (target: string | URL) => go('replace', target),
    reload: () => { navigations.push({ kind: 'reload', url: current.href }) },
    toString: () => current.href,
  }
  vi.stubGlobal('location', location)
  return { navigations, set: (next) => { current = new URL(next, current) } }
}
