import { describe, expect, it, vi } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'

// The rendered UI locale is the single source of the X-Locale header.
//
// The test environment answers en-US as the browser language and no core tool changes it, so the cases that need another
// browser language (Japanese, unsupported) are not written here.

// A fresh copy of the i18n and api modules reads the stored preference and the browser language again.
async function localeStack(stored: string | null) {
  expect(navigator.language).toBe('en-US')
  if (stored !== null) localStorage.setItem('preferred_locale', stored)
  vi.resetModules()
  const { default: i18n } = await import('@shared/i18n')
  const { default: api } = await import('@shared/api')
  return { api, i18n }
}

const sentLocales = () => apiFake.requests.map(
  (request) => Object.entries(request.headers).find(([name]) => name.toLowerCase() === 'x-locale')?.[1],
)

describe('the locale sent with a request', () => {
  it.each([
    { name: 'uses the English browser locale when no preference is stored', stored: null, expected: 'en' },
    { name: 'gives the stored locale priority over the browser locale', stored: 'ja', expected: 'ja' },
  ])('$name', async ({ stored, expected }) => {
    const { api, i18n } = await localeStack(stored)
    apiFake.on('GET /locale-probe', apiFake.ok({}))

    await api.get('/locale-probe')

    expect(i18n.global.locale.value).toBe(expected)
    expect(sentLocales()).toEqual([expected])
  })

  it('uses a runtime locale switch on the very next request without a reload', async () => {
    const { api, i18n } = await localeStack('ko')
    apiFake.on('GET /before-switch', apiFake.ok({}))
    apiFake.on('GET /after-switch', apiFake.ok({}))

    await api.get('/before-switch')
    i18n.global.locale.value = 'ja'
    await api.get('/after-switch')

    expect(i18n.global.locale.value).toBe('ja')
    expect(sentLocales()).toEqual(['ko', 'ja'])
  })
})
