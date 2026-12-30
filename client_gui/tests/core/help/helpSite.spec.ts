import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { helpPageUrl, openHelp } from '@/core/help/helpSite'
import { windowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'

const HELP = 'GET /api/v1/system/help'
const showLanguage = (language: string) => { (i18n.global.locale as unknown as { value: string }).value = language }

beforeEach(() => {
  showLanguage('ko')
})

describe('the help site opened from a menu', () => {
  it('builds the three page addresses on this server and on another one', () => {
    const here = window.location.origin
    expect([helpPageUrl('/help/', 'home'), helpPageUrl('/help/', 'tutorial'), helpPageUrl('/help/', 'shortcuts')])
      .toEqual([`${here}/help/ko/`, `${here}/help/ko/tutorial/`, `${here}/help/ko/shortcuts/`])
    const base = 'https://example.com/docs/help'
    expect([helpPageUrl(base, 'home'), helpPageUrl(`${base}/`, 'tutorial'), helpPageUrl(base, 'shortcuts')])
      .toEqual([`${base}/ko/`, `${base}/ko/tutorial/`, `${base}/ko/shortcuts/`])
  })

  it.each(['ko', 'en', 'ja'])('leads to the three pages in the language of the screen: %s', (language) => {
    showLanguage(language)
    const base = 'https://example.com/help/'
    expect([helpPageUrl(base, 'home'), helpPageUrl(base, 'tutorial'), helpPageUrl(base, 'shortcuts')])
      .toEqual([`${base}${language}/`, `${base}${language}/tutorial/`, `${base}${language}/shortcuts/`])
  })

  it('leads to the Korean pages when the help is not written in the language of the screen', () => {
    showLanguage('fr')
    expect(helpPageUrl('https://example.com/help/', 'tutorial')).toBe('https://example.com/help/ko/tutorial/')
  })

  it('opens the language shown at each click, also when it changes while the address is read', async () => {
    const hold = apiFake.hold()
    apiFake.on(HELP, hold.reply, apiFake.ok({ base_url: 'https://example.com/help/' }))
    const opened = windowOpenCapture()
    const first = openHelp('home')
    showLanguage('ja')
    hold.release(apiFake.ok({ base_url: 'https://example.com/help/' }))
    await first
    await openHelp('home')
    expect(opened.windows.map((tab) => tab.location.href)).toEqual(['https://example.com/help/ko/', 'https://example.com/help/ja/'])
  })

  it('opens an empty tab at once and moves it when the address is there', async () => {
    const hold = apiFake.hold()
    apiFake.on(HELP, hold.reply)
    const opened = windowOpenCapture()
    const done = openHelp('tutorial')
    expect(opened.calls).toEqual([{ url: '', target: '_blank', features: undefined }])
    expect(opened.windows[0]!.opener).toBeNull()
    expect(opened.windows[0]!.location.href).toBe('')

    hold.release(apiFake.ok({ base_url: 'https://example.com/help/' }))
    expect(await done).toBe(true)
    expect(opened.windows[0]!.location.href).toBe('https://example.com/help/ko/tutorial/')
    expect(opened.windows[0]!.closed).toBe(false)
  })

  it('reads the address again on every opening', async () => {
    apiFake.on(HELP, apiFake.ok({ base_url: '/help/' }), apiFake.ok({ base_url: 'https://example.com/help/' }))
    const opened = windowOpenCapture()
    await openHelp('home')
    await openHelp('home')
    expect(opened.windows.map((tab) => tab.location.href)).toEqual([`${window.location.origin}/help/ko/`, 'https://example.com/help/ko/'])
  })

  it('closes the empty tab when the address cannot be read or is no address', async () => {
    apiFake.on(HELP, notFound(), apiFake.ok({ base_url: 'javascript:alert(1)' }))
    const opened = windowOpenCapture()
    expect(await openHelp('home')).toBe(false)
    expect(await openHelp('home')).toBe(false)
    expect(opened.windows.map((tab) => [tab.closed, tab.location.href])).toEqual([[true, ''], [true, '']])
  })

  it('says so when the browser refuses the tab, without reading anything', async () => {
    const read = apiFake.on(HELP, apiFake.ok({ base_url: '/help/' }))
    windowOpenCapture({ blocked: true })
    expect(await openHelp('home')).toBe(false)
    expect(read.requests).toEqual([])
  })
})
