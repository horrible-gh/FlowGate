// Opens a page of the help site in a new tab, for every menu that leads there. The site is served by this server or by
// another web server, which an administrator chooses at any time, so its address is read on every opening.
import { getRequest } from '@shared/api'

/** The page addresses of the help site, which stay the same in every version. Only Korean is written so far. */
const PAGES = { home: 'ko/', tutorial: 'ko/tutorial/', shortcuts: 'ko/shortcuts/' } as const
export type HelpPage = keyof typeof PAGES

/** A page under `base`: a path on this server, or the full address of another web server (a sub path included). */
export function helpPageUrl(base: string, page: HelpPage): string {
  const root = new URL(base.endsWith('/') ? base : `${base}/`, window.location.href)
  return new URL(PAGES[page], root).href
}

/**
 * Opens the page. False when the address could not be read or the browser refused the tab. Call it straight from the
 * click: the empty tab is opened before the address is read, because a tab opened after a wait is blocked as a pop-up.
 */
export async function openHelp(page: HelpPage): Promise<boolean> {
  const tab = window.open('', '_blank')
  if (!tab) return false
  // The help site may be another server's: it gets no way back to this window.
  tab.opener = null
  try {
    const { data } = await getRequest<{ base_url: string }>('/api/v1/system/help')
    tab.location.href = helpPageUrl(data.base_url, page)
    return true
  } catch {
    tab.close()
    return false
  }
}
